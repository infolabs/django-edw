/*
 * Общие для офлайн-сборки (scripts/build.mjs) и офлайн-тестов (scripts/test.mjs)
 * помощники: разрешение предсобранного node_modules и плагины esbuild.
 *
 * Никаких npm install: пакеты берутся из EDW_NODE_MODULES (по умолчанию —
 * /home/agent/workspace/venvs/edw-frontend/node_modules).
 */
import fs from 'node:fs';
import {createRequire} from 'node:module';
import path from 'node:path';
import {fileURLToPath} from 'node:url';


export const FRONTEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
export const REPO_DIR = path.resolve(FRONTEND_DIR, '..');
export const SRC_DIR = path.join(FRONTEND_DIR, 'src');
export const VENDOR_DIR = path.join(SRC_DIR, 'vendor');

const LOCAL_NODE_MODULES = path.join(FRONTEND_DIR, 'node_modules');
export const NODE_MODULES = process.env.EDW_NODE_MODULES
  || process.env.NODE_PATH
  || (fs.existsSync(LOCAL_NODE_MODULES)
    ? LOCAL_NODE_MODULES
    : '/home/agent/workspace/venvs/edw-frontend/node_modules');

export const BUNDLE_DIR = path.join(REPO_DIR, 'backend', 'edw', 'static', 'edw', 'js');
export const BUNDLE_FILE = path.join(BUNDLE_DIR, 'bundle.js');
export const CSS_BUNDLE_DIR = path.join(REPO_DIR, 'backend', 'edw', 'static', 'edw', 'css');
export const CSS_BUNDLE_FILE = path.join(CSS_BUNDLE_DIR, 'edw.min.css');

// ESM-резолвер node не использует NODE_PATH, поэтому инструменты сборки
// (esbuild, less) подгружаются из предсобранного дерева через createRequire.
const nodeModulesRequire = createRequire(path.join(NODE_MODULES, 'index.js'));

export const esbuild = nodeModulesRequire('esbuild');
export const less = nodeModulesRequire('less');

// Пакеты, объявленные в package.json, но отсутствующие в офлайн-дереве.
// Если пакет установлен — используется он сам, иначе — заглушка из src/vendor.
export const OPTIONAL_PACKAGES = {
  'react-google-maps': path.join(VENDOR_DIR, 'react-google-maps.js'),
  'react-yandex-maps': path.join(VENDOR_DIR, 'react-yandex-maps.js'),
  'color': path.join(VENDOR_DIR, 'color.js'),
};


export function isInstalled(name) {
  const candidates = [
    path.join(NODE_MODULES, name, 'package.json'),
    path.join(FRONTEND_DIR, 'node_modules', name, 'package.json'),
  ];
  return candidates.some((candidate) => fs.existsSync(candidate));
}


// Less компилируется как в отдельный статический CSS-файл (edw.min.css для
// мгновенной отрисовки без FOUC при подключении через <link>), так и в
// встроенный модуль для обратной совместимости со страницами, подключающими
// только bundle.js (если edw.min.css уже подключён в <head>, повторная вставка
// <style> пропускается).
function styleInjectionModule(css, filename) {
  return `(function () {
  if (typeof document === 'undefined')
    return;
  if (typeof document.querySelector === 'function' && document.querySelector('link[rel="stylesheet"][href*="edw/css/edw.min.css"], link[data-edw-stylesheet]'))
    return;
  var css = ${JSON.stringify(css)};
  var attr = 'data-edw-style';
  var id = ${JSON.stringify(path.basename(filename))};
  var existing = typeof document.querySelector === 'function' ? document.querySelector('style[' + attr + '="' + id + '"]') : null;
  if (existing)
    existing.textContent = css;
  else {
    var style = document.createElement('style');
    style.setAttribute(attr, id);
    style.appendChild(document.createTextNode(css));
    var firstSiteSheet = (document.head && typeof document.head.querySelector === 'function')
      ? document.head.querySelector('link[rel="stylesheet"], style:not([' + attr + '])')
      : null;
    if (firstSiteSheet)
      document.head.insertBefore(style, firstSiteSheet);
    else
      document.head.appendChild(style);
  }
})();
`;
}


export async function compileLessFile(lessPath, {minify = true} = {}) {
  const source = await fs.promises.readFile(lessPath, 'utf8');
  const rendered = await less.render(source, {
    filename: lessPath,
    paths: [path.dirname(lessPath)],
    math: 'always',
    javascriptEnabled: false,
  });
  if (!minify)
    return rendered.css;
  const transformed = await esbuild.transform(rendered.css, {
    loader: 'css',
    minify: true,
    legalComments: 'none',
  });
  return transformed.code.trim();
}


export const lessPlugin = {
  name: 'edw-less',
  setup(build) {
    build.onLoad({filter: /\.less$/}, async (args) => {
      const css = await compileLessFile(args.path, {minify: true});
      return {
        contents: styleInjectionModule(css, args.path),
        loader: 'js',
        resolveDir: path.dirname(args.path),
      };
    });
  },
};


// Always use React 18/19-compatible vendor map adapters; legacy npm react-google-maps@6 uses removed React.PropTypes.
const ALWAYS_VENDOR = new Set(['react-google-maps', 'react-yandex-maps']);

export const optionalVendorPlugin = {
  name: 'edw-optional-vendor',
  setup(build) {
    build.onResolve({filter: /^(react-google-maps|react-yandex-maps|color)$/}, (args) => {
      const fallback = OPTIONAL_PACKAGES[args.path];
      if (!fallback)
        return null;
      if (!ALWAYS_VENDOR.has(args.path) && isInstalled(args.path))
        return null;
      return {path: fallback};
    });
  },
};


// webpack-конфиг разрешал модули через resolve.modules (src первым каталогом),
// поэтому в исходниках встречаются импорты вида 'components/Root',
// 'constants/Entities', 'reducers'. Здесь то же самое: сначала src, потом
// настоящий node_modules предсобранного дерева.
export const srcAliasPlugin = {
  name: 'edw-src-alias',
  setup(build) {
    build.onResolve({filter: /^[^.@/]/}, (args) => {
      const base = path.join(SRC_DIR, args.path);
      const candidates = [base, `${base}.js`, path.join(base, 'index.js')];
      for (const candidate of candidates) {
        if (fs.existsSync(candidate) && fs.statSync(candidate).isFile())
          return {path: candidate};
      }
      return null;
    });
  },
};


export function baseOptions() {
  return {
    absWorkingDir: FRONTEND_DIR,
    bundle: true,
    nodePaths: [NODE_MODULES],
    // Исходники EDW — .js с JSX (как в webpack babel-loader).
    loader: {'.js': 'jsx'},
    jsx: 'transform',
    define: {
      'process.env.NODE_ENV': '"production"',
    },
    plugins: [optionalVendorPlugin, srcAliasPlugin, lessPlugin],
    logLevel: 'silent',
  };
}
