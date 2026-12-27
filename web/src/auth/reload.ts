/** Starts the app again, at another address if given. Only this empties the page's memory for sure. */
export function reload(address?: string) {
  if (address) window.history.replaceState(null, "", address);
  window.location.reload();
}
