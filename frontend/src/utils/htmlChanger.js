export function addTargetBlankForHtml(htmlString) {
  if (!htmlString || typeof htmlString !== 'string')
    return htmlString || '';

  if (typeof document !== 'undefined' && typeof document.createElement === 'function') {
    const tempDiv = document.createElement('div');
    if ('innerHTML' in tempDiv && typeof tempDiv.querySelectorAll === 'function') {
      tempDiv.innerHTML = htmlString;
      const links = tempDiv.querySelectorAll('a');
      links.forEach((link) => {
        link.setAttribute('target', '_blank');
        link.setAttribute('rel', 'noopener noreferrer');
      });
      return tempDiv.innerHTML;
    }
  }

  return htmlString.replace(/<a\b(?![^>]*\btarget=)/gi, '<a target="_blank" rel="noopener noreferrer"');
}
