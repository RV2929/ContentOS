(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.DashboardMode = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  function normalizeHost(hostname) {
    return String(hostname || '').trim().toLowerCase();
  }

  function isStaticMirrorHost(hostname) {
    const host = normalizeHost(hostname);
    return host === 'vercel.app' || host.endsWith('.vercel.app');
  }

  function isInteractiveHost(hostname) {
    const host = normalizeHost(hostname);
    return (
      host === 'localhost' ||
      host === '127.0.0.1' ||
      host === 'up.railway.app' ||
      host.endsWith('.up.railway.app')
    );
  }

  // Read-only only on the static Vercel mirror, or when the Express health
  // endpoint is missing. Local, Railway, and other self-hosted backends stay
  // interactive when /api/health is available.
  function computeReadonly({ hostname, healthAvailable } = {}) {
    if (isStaticMirrorHost(hostname)) return true;
    return !healthAvailable;
  }

  return {
    isStaticMirrorHost,
    isInteractiveHost,
    computeReadonly,
  };
});
