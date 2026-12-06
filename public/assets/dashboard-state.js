window.PermitDashboardConfig = Object.freeze({
  filename: 'colorado-construction-matching.csv',
  showConfidence: true,
  identity(permit) {
    return permit.jurisdiction === 'Boulder' ? permit.raw?.official_permit_id : null;
  },
  evidence(url) {
    const route = url.pathname.toLowerCase();
    if (url.hostname === 'accela-aca.fcgov.com' && route === '/citizenaccess/cap/capdetail.aspx' &&
        url.searchParams.get('agencyCode') === 'FTCOLLINS' && url.searchParams.has('capID1')) return url.href;
    if (url.hostname === 'onlineportal.larimer.org' && url.hash.startsWith('#/permit/')) return url.href;
    if (url.hostname === 'services.arcgis.com' && route.endsWith('/query') && url.searchParams.has('where') &&
        (route.includes('/all_permits_view/') || route.includes('/construction_permits/'))) return url.href;
    return '';
  },
  issuerScope(issuer) {
    return issuer === 'Pikes Peak Regional Building Department'
      ? 'Verified scope: new single-family permits from the official Pikes Peak report.' : '';
  }
});
