/* Zero-jQuery Jinn/GoGen drag-and-drop MPTT tree controller for TermAdmin & DataMartAdmin */
(() => {
  'use strict';

  function bootThemeTree() {
    const tree = document.getElementById('theme-tree');
    if (!tree || tree.dataset.edwTreeReady === '1') return;
    tree.dataset.edwTreeReady = '1';

    const statusBox = document.getElementById('theme-move-status');
    const movePattern = tree.dataset.movePattern || '';
    const entityKind = tree.dataset.entityKind || 'term';
    const isDatamart = entityKind === 'datamart';
    const isPage = entityKind === 'page';
    const maxDepth = Number(tree.dataset.maxDepth || 12);
    const DRAG_THRESHOLD_PX = 5;

    let busy = false;
    let dragState = null;
    let suppressClickUntil = 0;

    function csrfToken() {
      const fromInput =
        document.querySelector('#logout-form input[name="csrfmiddlewaretoken"]')?.value ||
        document.querySelector('input[name="csrfmiddlewaretoken"]')?.value ||
        '';
      if (fromInput) return fromInput;
      const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
      return m ? decodeURIComponent(m[1]) : '';
    }

    function showStatus(kind, text) {
      if (!statusBox) return;
      statusBox.dataset.kind = kind;
      statusBox.textContent = text;
      statusBox.hidden = !text;
    }

    function ownBar(li) {
      return li.querySelector(':scope > details > summary.theme-bar, :scope > .theme-leaf.theme-bar');
    }

    function nodeTitle(li) {
      return ownBar(li)?.querySelector('.theme-title')?.textContent?.trim() || ('#' + li.dataset.nodeId);
    }

    function workingDepth(li) {
      let depth = 0;
      let cur = li;
      while (cur) {
        depth += 1;
        cur = cur.parentElement?.closest('li[data-node-id]');
      }
      return depth;
    }

    function subtreeHeight(li) {
      const childLis = li.querySelectorAll(':scope > details > ul.theme-level > li[data-node-id]');
      let max = 0;
      for (const child of childLis) {
        max = Math.max(max, 1 + subtreeHeight(child));
      }
      return max;
    }

    function evaluateDrop(dragLi, clientX, clientY) {
      const hit = document.elementFromPoint(clientX, clientY);
      const targetBar = hit?.closest('#theme-tree .theme-bar');
      if (!targetBar) return null;
      const targetLi = targetBar.closest('li[data-node-id]');
      if (!targetLi || ownBar(targetLi) !== targetBar) return null;
      if (dragLi === targetLi || dragLi.contains(targetLi)) {
        return {
          targetLi,
          targetBar,
          position: null,
          valid: false,
          reason: isPage
            ? 'Нельзя перенести страницу внутрь самой себя.'
            : isDatamart
              ? 'Нельзя перенести витрину внутрь самой себя.'
              : 'Нельзя перенести термин внутрь самого себя.',
        };
      }

      const lockParent = dragLi.dataset.lockParent === '1';
      if (lockParent) {
        if (targetLi.parentElement !== dragLi.parentElement) {
          return {
            targetLi,
            targetBar,
            position: null,
            valid: false,
            reason: isPage
              ? 'Главная страница «/» всегда остаётся на верхнем уровне: разрешено менять только её порядок.'
              : isDatamart
                ? 'Установлен запрет смены родителя: разрешено менять только порядок витрин внутри текущего уровня.'
                : 'Установлен запрет смены родителя: разрешено менять только порядок терминов внутри текущего родителя.',
          };
        }
        const rect = targetBar.getBoundingClientRect();
        const relY = (clientY - rect.top) / Math.max(1, rect.height);
        const position = relY < 0.5 ? 'before' : 'after';
        return { targetLi, targetBar, position, valid: true, reason: '' };
      }

      const rect = targetBar.getBoundingClientRect();
      const relY = (clientY - rect.top) / Math.max(1, rect.height);
      const openFolder = targetLi.querySelector(':scope > details[open]') !== null;
      let position;
      if (relY < 0.27) position = 'before';
      else if (!openFolder && relY > 0.73) position = 'after';
      else position = 'inside';

      if (position === 'inside' && targetLi.dataset.dropInside !== '1') {
        return {
          targetLi,
          targetBar,
          position: null,
          valid: false,
          reason: isPage
            ? 'Внутрь главной страницы «/» подразделы не вкладываются — разместите раздел рядом на верхнем уровне.'
            : isDatamart
              ? 'Целевая витрина запрещает создание дочерних витрин.'
              : 'Целевой термин запрещает добавление дочерних узлов («Запрет дочерних терминов»).',
        };
      }

      const destParentLi = position === 'inside'
        ? targetLi
        : targetLi.parentElement?.closest('li[data-node-id]');
      if (destParentLi && destParentLi.dataset.dropInside !== '1') {
        return {
          targetLi,
          targetBar,
          position: null,
          valid: false,
          reason: isPage
            ? 'Целевой родительский узел не принимает вложенные подстраницы.'
            : isDatamart
              ? 'Родительская витрина запрещает добавление дочерних витрин.'
              : 'Родительский термин запрещает добавление дочерних узлов.',
        };
      }
      const parentDepth = destParentLi ? workingDepth(destParentLi) : 0;
      if (parentDepth + 1 + subtreeHeight(dragLi) > maxDepth) {
        return {
          targetLi,
          targetBar,
          position,
          valid: false,
          reason: `Превышена максимальная глубина дерева (${maxDepth} уровней).`,
        };
      }
      return { targetLi, targetBar, position, valid: true, reason: '' };
    }

    function isNoOpMove(dragLi, targetLi, position) {
      if (position === 'before' && dragLi.nextElementSibling === targetLi) return true;
      if (position === 'after' && dragLi.previousElementSibling === targetLi) return true;
      if (position === 'inside') {
        const curParent = dragLi.parentElement?.closest('li[data-node-id]');
        if (curParent === targetLi && dragLi.nextElementSibling === null) return true;
      }
      return false;
    }

    function ensureChildList(parentLi) {
      const existingDetails = parentLi.querySelector(':scope > details');
      if (existingDetails) {
        existingDetails.open = true;
        let ul = existingDetails.querySelector(':scope > ul.theme-level');
        if (!ul) {
          ul = document.createElement('ul');
          ul.className = 'theme-level';
          existingDetails.appendChild(ul);
        }
        return ul;
      }
      const leafDiv = parentLi.querySelector(':scope > .theme-leaf.theme-bar');
      const details = document.createElement('details');
      details.open = true;
      const summary = document.createElement('summary');
      summary.className = 'theme-bar';
      if (leafDiv) {
        while (leafDiv.firstChild) summary.appendChild(leafDiv.firstChild);
        parentLi.replaceChild(details, leafDiv);
      } else {
        parentLi.insertBefore(details, parentLi.firstChild);
      }
      const ul = document.createElement('ul');
      ul.className = 'theme-level';
      details.append(summary, ul);
      return ul;
    }

    function normalizeEmptyFolder(parentLi) {
      if (!parentLi) return;
      const details = parentLi.querySelector(':scope > details');
      const ul = details?.querySelector(':scope > ul.theme-level');
      if (!details || !ul || ul.children.length > 0) return;
      const summary = details.querySelector(':scope > summary.theme-bar');
      const leafDiv = document.createElement('div');
      leafDiv.className = 'theme-leaf theme-bar';
      if (summary) {
        while (summary.firstChild) leafDiv.appendChild(summary.firstChild);
      }
      parentLi.replaceChild(leafDiv, details);
    }

    function syncDepthsAndPaths(paths) {
      const allNodes = tree.querySelectorAll('li[data-node-id]');
      for (const li of allNodes) {
        let depth = 0;
        let p = li.parentElement?.closest('li[data-node-id]');
        while (p) {
          depth += 1;
          p = p.parentElement?.closest('li[data-node-id]');
        }
        li.dataset.depth = String(depth);
        const id = li.dataset.nodeId;
        if (paths && Object.hasOwn(paths, id)) {
          const bar = ownBar(li);
          const grip = bar?.querySelector('[data-grip]');
          if (grip) {
            grip.title = li.dataset.movable === '1'
              ? (li.dataset.lockParent === '1'
                ? `Изменить порядок без смены родителя (${paths[id]})`
                : `Перетащите узел (${paths[id]})`)
              : paths[id];
          }
          const pathCode = bar?.querySelector('[data-node-path]');
          if (pathCode) pathCode.textContent = paths[id];
          const liveLink = li.querySelector(':scope > .theme-actions a[data-live-link]');
          if (liveLink && !liveLink.dataset.isPreview) liveLink.href = paths[id];
        }
      }
    }

    function applyDomMove(dragLi, targetLi, position, paths) {
      const oldParentLi = dragLi.parentElement?.closest('li[data-node-id]');
      if (position === 'inside') {
        ensureChildList(targetLi).appendChild(dragLi);
      } else if (position === 'before') {
        targetLi.parentElement.insertBefore(dragLi, targetLi);
      } else {
        targetLi.after(dragLi);
      }
      normalizeEmptyFolder(oldParentLi);
      syncDepthsAndPaths(paths);
      dragLi.classList.remove('is-just-moved');
      void dragLi.offsetWidth;
      dragLi.classList.add('is-just-moved');
    }

    async function performMove(dragLi, targetLi, position) {
      if (busy || !movePattern) return;
      const token = csrfToken();
      const url = movePattern.replace('987654321', dragLi.dataset.nodeId);
      const params = new URLSearchParams({
        csrfmiddlewaretoken: token,
        target_id: targetLi.dataset.nodeId,
        position,
      });

      busy = true;
      try {
        const resp = await fetch(url, {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/x-www-form-urlencoded',
            'X-CSRFToken': token,
          },
          body: params.toString(),
        });
        let data = null;
        try {
          data = await resp.json();
        } catch (_) {
          data = null;
        }
        if (!resp.ok || data?.status !== 'ok') {
          showStatus(
            'error',
            data?.message || (isPage
              ? `Не удалось переместить страницу (код ${resp.status}).`
              : isDatamart
                ? `Не удалось переместить витрину (код ${resp.status}).`
                : `Не удалось переместить термин (код ${resp.status}).`)
          );
          return;
        }
        applyDomMove(dragLi, targetLi, position, data.paths || {});
        showStatus(
          'ok',
          isPage
            ? `Страница «${nodeTitle(dragLi)}» перемещена.`
            : isDatamart
              ? `Витрина «${nodeTitle(dragLi)}» перемещена.`
              : `Термин «${nodeTitle(dragLi)}» перемещён.`
        );
      } catch (_) {
        showStatus('error', 'Ошибка сети при сохранении новой позиции в дереве.');
      } finally {
        busy = false;
      }
    }

    function clearDropHighlight(state) {
      if (state?.hoverTimer) {
        clearTimeout(state.hoverTimer);
        state.hoverTimer = null;
        state.hoverFolderLi = null;
      }
      if (state?.dropBar) {
        state.dropBar.classList.remove('is-drop-before', 'is-drop-inside', 'is-drop-after');
        state.dropBar = null;
      }
    }

    function cleanupDrag() {
      if (!dragState) return;
      clearDropHighlight(dragState);
      dragState.li.classList.remove('is-dragging');
      dragState.ghost?.remove();
      document.body.classList.remove('theme-dragging');
      dragState = null;
    }

    tree.addEventListener('dragstart', ev => {
      ev.preventDefault();
    });

    tree.addEventListener('click', ev => {
      if (Date.now() < suppressClickUntil) {
        ev.preventDefault();
        ev.stopPropagation();
      }
    }, true);

    tree.addEventListener('pointerdown', ev => {
      if (busy || ev.button !== 0) return;
      if (ev.target.closest('a, button, input, select, textarea, dialog')) return;
      const bar = ev.target.closest('.theme-bar');
      const li = bar?.closest('li[data-node-id]');
      if (!bar || !li || ownBar(li) !== bar) return;
      dragState = {
        li,
        startX: ev.clientX,
        startY: ev.clientY,
        active: false,
        ghost: null,
        dropBar: null,
        drop: null,
        hoverTimer: null,
        hoverFolderLi: null,
      };
    });

    window.addEventListener('pointermove', ev => {
      if (!dragState) return;
      const dx = ev.clientX - dragState.startX;
      const dy = ev.clientY - dragState.startY;
      if (!dragState.active) {
        if (Math.hypot(dx, dy) < DRAG_THRESHOLD_PX) return;
        suppressClickUntil = Date.now() + 350;
        if (dragState.li.dataset.movable !== '1') {
          showStatus(
            'info',
            isDatamart
              ? 'Эта витрина защищена от перемещения.'
              : 'Этот узел защищён системными ограничениями и не перемещается.'
          );
          cleanupDrag();
          return;
        }
        dragState.active = true;
        dragState.li.classList.add('is-dragging');
        document.body.classList.add('theme-dragging');
        const ghost = document.createElement('div');
        ghost.className = 'theme-drag-ghost';
        ghost.textContent = nodeTitle(dragState.li);
        document.body.appendChild(ghost);
        dragState.ghost = ghost;
      }

      ev.preventDefault();
      if (dragState.ghost) {
        dragState.ghost.style.left = (ev.clientX + 14) + 'px';
        dragState.ghost.style.top = (ev.clientY + 12) + 'px';
      }

      const drop = evaluateDrop(dragState.li, ev.clientX, ev.clientY);
      dragState.drop = drop;

      if (dragState.dropBar && dragState.dropBar !== drop?.targetBar) {
        dragState.dropBar.classList.remove('is-drop-before', 'is-drop-inside', 'is-drop-after');
        dragState.dropBar = null;
      }

      if (drop && drop.valid) {
        drop.targetBar.classList.remove('is-drop-before', 'is-drop-inside', 'is-drop-after');
        drop.targetBar.classList.add('is-drop-' + drop.position);
        dragState.dropBar = drop.targetBar;
        if (dragState.ghost) dragState.ghost.dataset.invalid = '0';

        const closedDetails = drop.position === 'inside'
          ? drop.targetLi.querySelector(':scope > details:not([open])')
          : null;
        if (closedDetails && dragState.hoverFolderLi !== drop.targetLi) {
          if (dragState.hoverTimer) clearTimeout(dragState.hoverTimer);
          dragState.hoverFolderLi = drop.targetLi;
          dragState.hoverTimer = setTimeout(() => {
            closedDetails.open = true;
            dragState.hoverTimer = null;
          }, 500);
        } else if (!closedDetails && dragState.hoverTimer) {
          clearTimeout(dragState.hoverTimer);
          dragState.hoverTimer = null;
          dragState.hoverFolderLi = null;
        }
      } else {
        clearDropHighlight(dragState);
        if (dragState.ghost) dragState.ghost.dataset.invalid = drop ? '1' : '0';
      }
    }, { passive: false });

    window.addEventListener('pointerup', () => {
      if (!dragState) return;
      const { li, active, drop } = dragState;
      if (active) suppressClickUntil = Date.now() + 250;
      cleanupDrag();
      if (!active || !drop) return;
      if (!drop.valid) {
        if (drop.reason) showStatus('error', drop.reason);
        return;
      }
      if (isNoOpMove(li, drop.targetLi, drop.position)) return;
      void performMove(li, drop.targetLi, drop.position);
    });

    window.addEventListener('pointercancel', cleanupDrag);
    window.addEventListener('keydown', ev => {
      if (ev.key === 'Escape' && dragState?.active) {
        cleanupDrag();
        showStatus('info', 'Перенос отменён.');
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootThemeTree);
  } else {
    bootThemeTree();
  }
})();
