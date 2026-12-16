// Tree Actions
export const LOAD_TERMS_TREE = 'LOAD_TERMS_TREE';
export const RELOAD_TERMS_TREE = 'RELOAD_TERMS_TREE';
export const LOAD_TERM = 'LOAD_TERM';
export const TOGGLE_FILTERS = 'TOGGLE_FILTERS';
export const TOGGLE_TERM = 'TOGGLE_TERM';
export const TOGGLE_EXCLUDE_TERM = 'TOGGLE_EXCLUDE_TERM';
export const TOGGLE_EXPAND_TERM = 'TOGGLE_EXPAND_TERM';
export const RESET_BRANCH = 'BRANCH_RESET';
export const RESET_TERM = 'RESET_TERM';
export const RESET_ALL_TERMS = 'RESET_ALL_TERMS';
export const SET_TREE_FILTER_QUERY = 'SET_TREE_FILTER_QUERY';
export const SET_DATE_RANGE = 'SET_DATE_RANGE';
export const CALENDAR_TERM_SLUGS = ['added-year', 'added-month', 'added-day'];
export const SHOW_INFO = 'SHOW_TERM_INFO';
export const HIDE_INFO = 'HIDE_TERM_INFO';
export const NOTIFY_LOADING_TERMS = 'NOTIFY_LOADING_TERMS';
export const FAIL_LOADING_TERMS = 'FAIL_LOADING_TERMS';
// Native
export const SET_PREV_TAGGED_ITEMS = 'SET_PREV_TAGGED_ITEMS';

// Semantic Rules
export const SEMANTIC_RULE_OR = 10;
export const SEMANTIC_RULE_XOR = 20;
export const SEMANTIC_RULE_AND = 30;
// Native
export const semanticRules = {
  SEMANTIC_RULE_OR,
  SEMANTIC_RULE_XOR,
  SEMANTIC_RULE_AND,
};
// Structures
export const STRUCTURE_TRUNK = 'trunk';
export const STRUCTURE_LIMB = 'limb';
export const STRUCTURE_BRANCH = 'branch';
export const STRUCTURE_NULL = null;
// Native
export const structures = {
  STRUCTURE_TRUNK,
  STRUCTURE_LIMB,
  STRUCTURE_BRANCH,
  STRUCTURE_NULL,
};
// Specifications
export const STANDARD_SPECIFICATION = 10;
export const EXPANDED_SPECIFICATION = 20;
export const REDUCED_SPECIFICATION = 30;
// Native
export const specifications = {
  STANDARD_SPECIFICATION,
  EXPANDED_SPECIFICATION,
  REDUCED_SPECIFICATION,
};

// Multiple datamarts
export const CHANGE_ACTIVE_DATA_MART = 'CHANGE_ACTIVE_DATA_MART';
