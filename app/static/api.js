export async function api(path, options = {}) {
  const r = await fetch('/api/' + path, {
    ...options,
    headers: { 'Content-Type': 'application/json', 'X-Watchtower': '1', ...options.headers },
  });
  if (r.status === 401) {
    if (!document.querySelector('#pair-dialog').open)
      document.querySelector('#pair-dialog').showModal();
    throw Error('Authentication required. Enter a pairing code.');
  }
  if (!r.ok) {
    let err = await r.json().catch(() => ({}));
    throw Error(typeof err.detail === 'string' ? err.detail : 'Could not complete this request');
  }
  return r.json();
}
