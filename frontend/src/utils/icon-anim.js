export function triggerIconClick(el) {
  el.classList.remove('icon-clicked');
  void el.offsetWidth;
  el.classList.add('icon-clicked');
  setTimeout(() => el.classList.remove('icon-clicked'), 400);
}
