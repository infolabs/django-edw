const RU_DICT = {
  'Filters': 'Фильтры',
  'All': 'Все',
  'Sort': 'Сортировать',
  'Sort by': 'Сортировать',
  'Quantity': 'Кол-во',
  'View as': 'Вид',
  'List view': 'Список',
  'Tile view': 'Плитка',
  'Table view': 'Таблица',
  'Map view': 'На карте',
  'list': 'Список',
  'tile': 'Плитка',
  'table': 'Таблица',
  'map': 'Карта',
  'of': 'из',
  'from': 'из',
  'Loading...': 'Загрузка…',
  'No results': 'Ничего не найдено',
  'No data': 'Нет данных',
  'Selected': 'Выбрано',
  'Reset': 'Сбросить',
  'Clear search': 'Очистить поиск',
  'Reset section filter': 'Сбросить фильтр раздела',
  'Reset all filters': 'Сбросить все фильтры',
  'Search rubrics...': 'Поиск по рубрикам…',
  'Rubricator': 'Рубрикатор',
  'Active filters': 'Активные фильтры',
  'Close': 'Закрыть',
  'Collapse branch': 'Свернуть ветку',
  'Expand branch': 'Раскрыть ветку',
  'Excluded — click to include (✓)': 'Исключено — нажмите, чтобы включить (✓)',
  'Included — click to exclude (−)': 'Включено — нажмите, чтобы исключить (−)',
  'Excluded — click to remove exclusion': 'Исключено — нажмите, чтобы снять исключение',
  'Alt + click or [−] — exclude from selection': 'Alt + клик или [−] — исключить из выборки',
  'Exclude from selection (Alt + click)': 'Исключить из выборки (Alt + клик)',
  'Period': 'Период',
  '7 d.': '7 дн.',
  '30 d.': '30 дн.',
  'Year': 'Год',
  'today': 'сегодня',
  'From': 'С',
  'To': 'По',
  'Period start': 'Начало периода',
  'Period end': 'Конец периода',
  '10 y.': '10 л.',
  '5 y.': '5 л.',
  '3 y.': '3 г.',
  '1 y.': '1 г.',
  '3 mo.': '3 мес.',
  'By year': 'По годам',
  'More years': 'Ещё',
  'Collapse years': 'Свернуть',
  'Timeline': 'Шкала периодов',
  'Exclude': 'Исключить',
  'Remove filter': 'Удалить фильтр',
  'Term description': 'Описание термина',
  'No data to display': 'Нет данных для отображения',
  'Pagination': 'Страницы',
  'Previous page': 'Предыдущая страница',
  'Next page': 'Следующая страница',
  'Close filters': 'Скрыть фильтры',
};


export function isRussianDocument() {
  if (typeof document !== 'undefined' && document.documentElement) {
    const lang = (document.documentElement.lang || '').trim();
    if (lang)
      return /^ru\b/i.test(lang);
  }
  if (typeof navigator !== 'undefined' && typeof document !== 'undefined') {
    const navLang = (navigator.language || '').trim();
    if (navLang)
      return /^ru\b/i.test(navLang);
  }
  return false;
}


export function tr(key) {
  let translated = key;
  if (typeof gettext === 'function') {
    const res = gettext(key);
    if (typeof res === 'string' && res.length > 0)
      translated = res;
  } else if (typeof window !== 'undefined' && typeof window.gettext === 'function') {
    const res = window.gettext(key);
    if (typeof res === 'string' && res.length > 0)
      translated = res;
  }

  if (translated === key && isRussianDocument() && Object.prototype.hasOwnProperty.call(RU_DICT, key)) {
    return RU_DICT[key];
  }
  return translated;
}


export default tr;
