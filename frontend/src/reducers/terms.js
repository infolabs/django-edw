import { combineReducers } from 'redux';
import * as termConsts from 'constants/TermsTree';
import * as entityConsts from 'constants/Entities';

/* Tree Data Structures */

class Tree {
  constructor(json = []) {
    this.json = Array.isArray(json) ? json : [];
    this.hash = {};
    this.root = this.json2tree(this.json);
    this.loading = false;
  }

  clone() {
    const cloned = new Tree([]);
    cloned.json = this.json;
    cloned.loading = this.loading;
    const cloneItem = (node, parent = null) => {
      const copy = new Item({
        id: node.id,
        name: node.name,
        slug: node.slug,
        url: node.url,
        short_description: node.short_description,
        description: node.description,
        view_class: node.view_class,
        semantic_rule: node.semantic_rule,
        specification_mode: node.specification_mode,
        structure: node.structure,
        is_leaf: node.is_leaf,
        parent,
        children: [],
      });
      if (copy.id !== null)
        cloned.hash[copy.id] = copy;
      copy.children = (node.children || []).map((child) => cloneItem(child, copy));
      return copy;
    };
    cloned.root = cloneItem(this.root, null);
    return cloned;
  }

  merge(json = []) {
    const next = this.clone();
    next._mergeInto(Array.isArray(json) ? json : []);
    next.loading = false;
    return next;
  }

  _mergeInto(json) {
    for (const child of json) {
      const hashed = this.hash[child.id];
      const childNodes = Array.isArray(child.children) ? child.children : [];
      if (childNodes.length && hashed && !hashed.children.length) {
        hashed.children = this.json2tree(childNodes, hashed).children;
      }
      if (childNodes.length)
        this._mergeInto(childNodes);
    }
  }

  // Строим тематическое дерево
  json2tree(json = [], parent) {
    if (!parent)
      parent = new Item();

    let n = 0;
    const list = Array.isArray(json) ? json : [];
    for (const child of list) {
      if (child.structure !== termConsts.STRUCTURE_NULL)
        n++;
      const options = {
        id: child.id,
        name: child.name,
        slug: child.slug,
        url: child.url,
        short_description: child.short_description,
        view_class: child.view_class,
        semantic_rule: child.semantic_rule,
        specification_mode: child.specification_mode,
        structure: child.structure,
        is_leaf: child.is_leaf,
        parent: parent,
      };
      const item = new Item(options);
      this.hash[item.id] = item;
      item.children = this.json2tree(child.children || [], item).children;
      parent.children.push(item);
    }
    // Fix tree node semantic rule to 'OR' when rule is 'XOR' but multiple children are selected.
    if (parent.semantic_rule === termConsts.SEMANTIC_RULE_XOR && n > 1)
      parent.semantic_rule = termConsts.SEMANTIC_RULE_OR;

    return parent;
  }
}

class Item {
  constructor(options) {
    const defaults = {
      id: null,
      name: '',
      slug: '',
      url: '',
      short_description: '',
      description: '',
      view_class: '',
      semantic_rule: termConsts.SEMANTIC_RULE_AND,
      specification_mode: termConsts.STANDARD_SPECIFICATION,
      structure: termConsts.STRUCTURE_NULL,
      is_leaf: true,
      parent: null,
      children: [],
    };
    Object.assign(this, defaults, options);
  }

  get siblings() {
    return this.parent && this.parent.children
      ? this.parent.children.filter((item) => item.id !== this.id)
      : [];
  }

  isLimbDescendant() {
    let ret = this.structure === termConsts.STRUCTURE_LIMB;
    if (!ret && this.parent) {
      ret = this.parent.structure === termConsts.STRUCTURE_LIMB;
      if (!ret)
        ret = this.parent.isLimbDescendant();
    }
    return ret;
  }

  isLimbAndLeaf() {
    return this.structure === termConsts.STRUCTURE_LIMB && this.is_leaf;
  }

  isLimbOrAnd() {
    return (
      (this.parent && this.parent.semantic_rule === termConsts.SEMANTIC_RULE_AND) ||
      this.structure === termConsts.STRUCTURE_LIMB
    );
  }

  isLimbOrAndLeaf() {
    return (
      (this.parent && this.parent.semantic_rule === termConsts.SEMANTIC_RULE_AND && this.is_leaf) ||
      this.structure === termConsts.STRUCTURE_LIMB
    );
  }

  isVisible() {
    return (
      this.parent &&
      this.isLimbDescendant() &&
      !this.isLimbAndLeaf() &&
      !(this.parent.semantic_rule === termConsts.SEMANTIC_RULE_AND && this.is_leaf)
    );
  }
}

/* Tagged Data Structures */

class TaggedItems {
  constructor(json = []) {
    this.items = [];
    this.prevItems = [];
    this.cache = {};
    this.entities_ignore = true;

    this.json2tagged(json);
    this.json2cache(json);
  }

  createFromJson(json = []) {
    const next = new TaggedItems();
    next.json2tagged(json);
    next.json2cache(json);
    return next;
  }

  copy() {
    const ret = Object.assign(new TaggedItems(), this);
    ret.items = this.items.slice();
    ret.prevItems = this.prevItems.slice();
    ret.cache = {...this.cache};
    return ret;
  }

  json2tagged(json = []) {
    if (!Array.isArray(json))
      return;
    for (const child of json) {
      if (child.structure != null) {
        const pk = parseInt(child.id, 10);
        this[pk] = true;
        if (this.items.indexOf(pk) < 0)
          this.items.push(pk);
      }
      this.json2tagged(child.children);
    }
  }

  json2cache(json = []) {
    if (!Array.isArray(json))
      return;
    for (const child of json) {
      if (
        child.structure != null ||
        child.specification_mode === termConsts.EXPANDED_SPECIFICATION
      ) {
        const pk = parseInt(child.id, 10);
        this.cache[pk] = true;
      }
      this.json2cache(child.children);
    }
  }

  isInCache() {
    for (const pk of this.items) {
      if (!this.cache[parseInt(pk, 10)])
        return false;
    }
    return true;
  }

  setCache(json) {
    const ret = this.copy();
    ret.recache = true;
    ret.json2cache(json);
    return ret;
  }

  static isTaggable(item) {
    return !item.isLimbOrAndLeaf();
  }

  toggle(item) {
    if (
      item.isLimbOrAndLeaf() ||
      (item.isLimbOrAnd() && item.children.length)
    )
      return this;

    const ret = this.copy();
    ret.entities_ignore = item.isLimbOrAnd() && !item.is_leaf;

    if (ret[item.id])
      ret.untag(item);
    else
      ret.tag(item);

    return ret;
  }

  resetBranch(item) {
    const ret = this.copy();
    ret.entities_ignore = false;
    ret.untag(item);
    return ret;
  }

  resetTerm(item) {
    const ret = this.copy();
    ret.entities_ignore = false;
    for (const child of item.children || [])
      ret.untag(child);

    return ret;
  }

  tag(item) {
    if (item.parent && item.parent.semantic_rule !== termConsts.SEMANTIC_RULE_AND)
      this[item.id] = true;

    if (item.parent && item.parent.semantic_rule === termConsts.SEMANTIC_RULE_XOR)
      this.untagSiblings(item);

    if (item.id != null && this.items.indexOf(item.id) < 0)
      this.items.push(item.id);

    if (item.parent)
      this.tag(item.parent);
  }

  untag(item) {
    if (!item.isLimbOrAnd())
      this[item.id] = false;
    const index = this.items.indexOf(item.id);
    if (index > -1)
      this.items.splice(index, 1);

    for (const child of item.children || [])
      this.untag(child);
  }

  untagSiblings(item) {
    for (const sib of item.siblings)
      this.untag(sib);
  }

  isAnyTagged(arr = []) {
    return arr.some((el) => Boolean(this[el.id]));
  }

  isAncestorTagged(item) {
    if (
      item.structure !== termConsts.STRUCTURE_LIMB &&
      item.parent &&
      item.parent.semantic_rule !== termConsts.SEMANTIC_RULE_AND
    ) {
      if (this[item.parent.id])
        return true;
      return this.isAncestorTagged(item.parent);
    }
    return false;
  }

  setPrevTagged() {
    const ret = this.copy();
    ret.prevItems = this.items.slice();
    return ret;
  }
}

/* Expanded Data Structures */

class ExpandedItems {
  constructor(json = []) {
    this.json2items(json);
  }

  json2items(json = []) {
    if (!Array.isArray(json))
      return;
    for (const child of json) {
      const mode = child.specification_mode,
        is_standard = mode === termConsts.STANDARD_SPECIFICATION,
        is_expanded = mode === termConsts.EXPANDED_SPECIFICATION,
        is_leaf = child.is_leaf,
        is_limb = child.structure === termConsts.STRUCTURE_LIMB;

      this[child.id] = (is_standard && is_limb && !is_leaf) || is_expanded;

      this.json2items(child.children);
    }
  }

  toggle(item) {
    if (!item.isLimbOrAnd())
      return this;
    const next = Object.assign(new ExpandedItems([]), this);
    next[item.id] = !this[item.id];
    return next;
  }

  reload(json) {
    return new ExpandedItems(json);
  }
}

/* Requested Data Structures */

class Requested {
  constructor() {
    this.array = [];
  }

  toggle(item) {
    if (!this[item.id] && !(item.children && item.children.length)) {
      const next = Object.assign(new Requested(), this);
      next[item.id] = true;
      next.array = [...this.array, item.id];
      return next;
    }
    return this;
  }
}

/* Expanded Info Structures */

class ExpandedInfoItems {
  show(item) {
    const ei = new ExpandedInfoItems();
    ei[item.id] = true;
    return ei;
  }

  hide() {
    return new ExpandedInfoItems();
  }
}

/* Real and Potential items */

class RealPotentialItems {
  constructor(json) {
    const meta = json && json.results && json.results.meta,
      pots = (meta && meta.potential_terms_ids) || [],
      rils = (meta && meta.real_terms_ids) || [];
    this.has_metadata = Boolean(meta);
    this.pots = {};
    this.rils = {};
    if (!this.has_metadata)
      return;
    for (const pot of pots)
      this.pots[pot] = true;
    for (const ril of rils)
      this.rils[ril] = true;
  }
}


export function tree(state = new Tree([]), action) {
  switch (action.type) {
    case termConsts.LOAD_TERMS_TREE:
      return new Tree(action.json);
    case termConsts.RELOAD_TERMS_TREE:
      return state.merge(action.json);
    case termConsts.NOTIFY_LOADING_TERMS: {
      if (state.loading)
        return state;
      const next = Object.assign(new Tree([]), state);
      next.loading = true;
      return next;
    }
    case termConsts.FAIL_LOADING_TERMS: {
      if (!state.loading)
        return state;
      const next = Object.assign(new Tree([]), state);
      next.loading = false;
      return next;
    }
    default:
      return state;
  }
}


function details(state = {}, action) {
  switch (action.type) {
    case termConsts.LOAD_TERM: {
      const item = action.json;
      if (!item || item.id == null)
        return state;
      return {...state, [item.id]: item};
    }
    default:
      return state;
  }
}

function requested(state = new Requested(), action) {
  switch (action.type) {
    case termConsts.TOGGLE_TERM:
      return state.toggle(action.term);
    default:
      return state;
  }
}


function tagged(state = new TaggedItems(), action) {
  switch (action.type) {
    case termConsts.LOAD_TERMS_TREE:
      return new TaggedItems().createFromJson(action.json);
    case termConsts.RELOAD_TERMS_TREE:
      return state.setCache(action.json);
    case termConsts.TOGGLE_TERM:
      return state.toggle(action.term);
    case termConsts.RESET_TERM:
      return state.resetTerm(action.term);
    case termConsts.RESET_BRANCH:
      return state.resetBranch(action.term);
    case termConsts.SET_PREV_TAGGED_ITEMS:
      return state.setPrevTagged();
    default:
      return state;
  }
}


function expanded(state = new ExpandedItems([]), action) {
  switch (action.type) {
    case termConsts.LOAD_TERMS_TREE:
      return new ExpandedItems(action.json);
    case termConsts.RELOAD_TERMS_TREE:
      return state.reload(action.json);
    case termConsts.TOGGLE_TERM:
      return state.toggle(action.term);
    default:
      return state;
  }
}


function infoExpanded(state = new ExpandedInfoItems(), action) {
  switch (action.type) {
    case termConsts.SHOW_INFO:
      return state.show(action.term);
    case termConsts.HIDE_INFO:
      return state.hide(action.term);
    default:
      return state;
  }
}


function realPotential(state = new RealPotentialItems({}), action) {
  switch (action.type) {
    case entityConsts.LOAD_ENTITIES:
      return new RealPotentialItems(action.json);
    default:
      return state;
  }
}

const filters = (state = {active: false}, action) => {
  switch (action.type) {
    case termConsts.TOGGLE_FILTERS:
      return {...state, active: !state.active};
    default:
      return state;
  }
};


const terms = combineReducers({
  tree,
  details,
  requested,
  tagged,
  expanded,
  infoExpanded,
  realPotential,
  filters,
});


export default terms;
