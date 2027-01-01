import { api } from './api.js';
import { startPlayers } from './player.js';
const icons = {
  timelapse:
    '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2M12 3v1M21 12h-1M12 21v-1M3 12h1"/>',
  scan: '<path d="M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5"/><circle cx="12" cy="12" r="4"/>',
  settings:
    '<path d="m9 3-.5 2-2 .9-1.8-.6-2 3.4 1.5 1.4v2.3l-1.5 1.4 2 3.4 1.8-.6 2 .9.5 2h4l.5-2 2-.9 1.8.6 2-3.4-1.5-1.4v-2.3l1.5-1.4-2-3.4-1.8.6-2-.9L13 3Z"/><circle cx="11" cy="11.7" r="3"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5"/>',
  moon: '<path d="M20.9 13A9 9 0 0 1 11 3.1 9 9 0 1 0 20.9 13Z"/>',
  camera: '<rect x="3" y="5" width="14" height="14" rx="3"/><path d="m17 10 4-3v10l-4-3"/>',
  film: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M7 3v18M17 3v18M3 8h4m-4 8h4M17 8h4m-4 8h4"/>',
  star: '<path d="m12 3 2.8 5.7 6.3.9-4.6 4.5 1.1 6.3-5.6-3-5.6 3 1.1-6.3L3 9.6l6.2-.9Z"/>',
  box: '<path d="m12 3 9 5v9l-9 5-9-5V8Z M3 8l9 5 9-5M12 13v9M7.5 5.5l9 5v4"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/>',
  sliders:
    '<path d="M4 6h5m4 0h7M4 12h9m4 0h3M4 18h3m4 0h9"/><circle cx="11" cy="6" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="9" cy="18" r="2"/>',
  drive: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 14h18M7 17h.01M11 17h.01"/>',
  refresh: '<path d="M20 7v5h-5M4 17v-5h5M5 8a7 7 0 0 1 12-3l3 3M4 16l3 3a7 7 0 0 0 12-3"/>',
  expand: '<path d="M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5"/>',
  play: '<path d="m9 5 11 7-11 7Z"/>',
  shield: '<path d="m12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6Z"/><path d="m8 12 3 3 5-6"/>',
  arrow: '<path d="M4 12h16m-6-6 6 6-6 6"/>',
};
const icon = (n) =>
  `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${icons[n] || icons.camera}</svg>`;
document.querySelectorAll('[data-icon]').forEach((e) => (e.innerHTML = icon(e.dataset.icon)));
const $ = (s) => document.querySelector(s),
  esc = (s) =>
    String(s ?? '').replace(
      /[&<>"']/g,
      (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
    );
const bytes = (n) =>
  n >= 2 ** 30 ? (n / 2 ** 30).toFixed(1) + ' GiB' : (n / 2 ** 20).toFixed(1) + ' MiB';
const niceDate = (s) => new Date(s).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
const niceTime = (s) =>
  new Date(s).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
let cams = [],
  overview = {},
  page = 'live',
  pageNo = 0,
  filterCam = '',
  filterDate = '',
  filterCategories = [],
  generation = 0,
  timer;
const names = {
  objects: [
    '',
    'Object detection',
    'People, vehicles, and animals detected across the full camera image.',
    'Object detection',
  ],
  live: ['', 'Live cameras', 'Continuous video from all configured cameras.', 'Live cameras'],
  recordings: [
    '',
    'Recordings',
    'Filter by camera and date. Star a recording to protect it from automatic deletion.',
    'Recordings',
  ],
  starred: [
    '',
    'Starred recordings',
    'Verified copies excluded from automatic deletion.',
    'Starred recordings',
  ],
  deliveries: [
    '',
    'Delivery detection',
    'Compare before and after images. Optional reviews update your statistics without changing detection.',
    'Delivery detection',
  ],
  timelapses: [
    '',
    'Timelapses',
    'Daily time-compressed recordings, organised by camera.',
    'Timelapses',
  ],
  settings: [
    '',
    'System settings',
    'Configure AWS Rekognition, cameras, delivery detection, and timelapses.',
    'System settings',
  ],
  storage: [
    '',
    'System status',
    'Disk usage, retention policies, and service status.',
    'System status',
  ],
};
const camName = (id) => cams.find((c) => c.id === id || c.archive_name === id)?.name || id;
function toast(text, error = false) {
  $('#toast').textContent = text;
  $('#toast').classList.toggle('error', error);
  $('#toast').hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => ($('#toast').hidden = true), 6500);
}
function empty(title, text, ico = 'film') {
  return `<div class="empty">${icon(ico)}<h2>${title}</h2><p>${text}</p></div>`;
}
function stat(label, value, note) {
  return `<div class="stat"><div class="stat-label">${label}</div><div class="stat-value">${value}</div><div class="stat-note">${note}</div></div>`;
}
function storageBar() {
  return `<div class="storage-bar"><span style="width:${overview.disk.used_percent}%"></span></div><div class="storage-legend"><span>${bytes(overview.disk.used)} used</span><span>${bytes(overview.disk.free)} available</span></div>`;
}
async function render() {
  const current = ++generation;
  page = (location.hash.slice(1) || 'live').split('?')[0];
  if (!names[page]) page = 'live';
  document
    .querySelectorAll('[data-page]')
    .forEach((e) => e.classList.toggle('active', e.dataset.page === page));
  const n = names[page];
  $('#eyebrow').textContent = n[0];
  $('#eyebrow').hidden = !n[0];
  $('#title').textContent = n[1];
  $('#subtitle').textContent = n[2];
  $('#section-name').textContent = n[3];
  document.title = n[3] + ' · Watchtower';
  $('#heading-actions').innerHTML = '';
  $('#content').innerHTML = '<div class="loading">Loading…</div>';
  try {
    [cams, overview] = await Promise.all([api('cameras'), api('overview')]);
    if (current !== generation) return;
    $('#star-count').textContent = overview.starred;
    document.body.classList.toggle('viewer', overview.role === 'viewer');
    if (overview.role === 'viewer' && ['settings', 'storage'].includes(page)) {
      location.replace('#live');
      return;
    }
    const html = await {
      live: livePage,
      recordings: archivePage,
      starred: archivePage,
      timelapses: archivePage,
      deliveries: deliveryPage,
      objects: objectsPage,
      settings: settingsPage,
      storage: storagePage,
    }[page]();
    if (current !== generation) return;
    $('#content').innerHTML = html;
    bindPage();
  } catch (e) {
    if (current === generation)
      $('#content').innerHTML = empty('Unable to load data', esc(e.message), 'refresh');
  }
}
async function livePage() {
  $('#heading-actions').innerHTML =
    '<button class="button" id="pause-live" aria-pressed="false">Pause live view</button>';
  const recent = await api('recordings?page=0');
  return `<div class="stats">${stat('Cameras', `${cams.length} <small>configured</small>`, 'Shared, continuous live streams')}${stat('Recordings', (overview.counts.recording || 0).toLocaleString(), 'Recording archive')}${stat('Starred recordings', overview.starred, 'Verified copies kept separately')}${stat('Space available', bytes(overview.disk.free), 'Across the shared system disk')}</div>
 <div class="section-row"><h2>Cameras</h2><span>Standard quality · use the HD button for high quality</span></div><div class="camera-grid">${cams.map((c, i) => `<article class="camera-card"><div class="camera-media"><div class="camera-overlay"><span class="live-tag"><span class="dot"></span>CONNECTING</span><span class="camera-number">CAM ${String(i + 1).padStart(2, '0')}</span></div><camera-player data-cam="${c.id}"></camera-player></div><div class="camera-caption"><div><h3>${esc(c.name)}</h3><small>${[c.settings.delivery ? 'Delivery detection enabled' : '', c.settings.timelapse ? 'Timelapse enabled' : ''].filter(Boolean).join(' · ')}</small></div><div class="caption-actions"><button class="icon-button" data-live="${c.id}" aria-label="Open ${esc(c.name)} in high quality" title="Open high quality" >HD</button></div></div></article>`).join('')}</div>
 <div class="lower-grid"><section class="panel"><div class="panel-heading"><h2>Recently recorded</h2><a href="#recordings">View archive →</a></div>${
   recent.items
     .slice(0, 3)
     .map(
       (r) =>
         `<button class="mini-recording" data-play="${r.id}" data-title="${esc(camName(r.camera))} · ${esc(r.captured)}"><img src="/api/recordings/${r.id}/thumbnail" alt="" loading="lazy"><span><strong>${esc(camName(r.camera))}</strong><small>${niceDate(r.captured)} · ${bytes(r.bytes)}</small></span><span class="mini-time">${niceTime(r.captured)}</span></button>`,
     )
     .join('') || '<p>The archive is being indexed. Check back in a moment.</p>'
 }</section><section class="panel"><div class="panel-heading"><h2>Disk usage</h2>${icon('drive')}</div><div class="stat-value">${overview.disk.used_percent}% <small>in use</small></div>${storageBar()}<p style="margin-top:17px;font-size:11px">Archive retention depends on your recorder. Starred recordings are stored separately.</p><a class="button" style="margin-top:18px" href="#storage">Manage storage ${icon('arrow')}</a></section></div>`;
}
async function archivePage() {
  const kind = page === 'timelapses' ? 'timelapse' : 'recording';
  const query = new URLSearchParams({
    page: pageNo,
    kind,
    camera: filterCam,
    date: filterDate,
    starred: page === 'starred',
    categories: page === 'timelapses' ? '' : filterCategories.join(','),
  });
  const result = await api('recordings?' + query);
  let top =
    page === 'starred'
      ? `<div class="note">${icon('shield')}<div><strong>Protected copies</strong> Starring creates and verifies a separate copy. Removing the star restores automatic cleanup after a 24-hour grace period.</div></div>`
      : '';
  if (page === 'timelapses') {
    $('#heading-actions').innerHTML = '<a class="button" href="#settings">Configure timelapses</a>';
  }
  return (
    top +
    (page !== 'timelapses' ? categoryFilters() : '') +
    `<div class="filters"><label class="visually-hidden" for="camera-filter">Camera</label><select id="camera-filter"><option value="">All cameras</option>${cams.map((c) => `<option value="${esc(c.archive_name)}" ${c.archive_name === filterCam ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select><label for="date-filter">Date</label><input id="date-filter" type="date" value="${esc(filterDate)}"><button class="button" id="clear-filters">Reset</button><span class="result-count">${result.total.toLocaleString()} ${kind === 'timelapse' ? 'timelapses' : 'recordings'}</span></div>` +
    (result.items.length
      ? `<div class="recording-grid">${result.items.map((r) => `<article class="recording-card"><button class="recording-preview" ${page === 'objects' ? 'data-recording-image' : 'data-play'}="${r.id}" data-title="${esc(camName(r.camera))} · ${esc(r.captured)}" aria-label="${page === 'objects' ? 'Enlarge detection for' : 'Play'} ${esc(camName(r.camera))}, ${esc(r.captured)}"><img src="/api/recordings/${r.id}/${page === 'objects' ? 'detection-preview' : 'thumbnail'}" alt="" loading="lazy"><span class="play-overlay">${icon(page === 'objects' ? 'expand' : 'play')}</span></button><div class="recording-info"><div><h3>${esc(camName(r.camera))}</h3><small>${niceDate(r.captured)}${kind === 'recording' ? ' · ' + niceTime(r.captured) : ''} · ${bytes(r.bytes)}</small>${r.kind === 'recording' ? `<p class="recording-labels">${(r.categories || []).map((c) => esc(categoryNames[c])).join(' · ') || { complete: 'No objects detected', failed: 'Classification unavailable' }[r.analysis_state] || 'Classification pending'}</p>` : ''}${r.starred ? '<span class="protected-label">★ Starred</span>' : r.preserved ? '<span class="protected-label">Awaiting automatic cleanup</span>' : ''}</div><div class="recording-actions"><a class="star-button download-button" href="/api/recordings/${r.id}/video?download=true" download title="Download video" aria-label="Download ${esc(camName(r.camera))}, ${esc(r.captured)}">${icon('download')}</a><button class="star-button ${r.starred ? 'starred' : ''}" data-star="${r.id}" data-enabled="${!r.starred}" aria-label="${r.starred ? 'Remove star from' : 'Star and protect'} recording" aria-pressed="${!!r.starred}">${icon('star')}</button></div></div></article>`).join('')}</div><div class="pager"><button class="button" id="prev-page" ${pageNo === 0 ? 'disabled' : ''}>← Previous</button><span>Page ${pageNo + 1} of ${Math.ceil(result.total / 24)}</span><button class="button" id="next-page" ${(pageNo + 1) * 24 >= result.total ? 'disabled' : ''}>Next →</button></div>`
      : empty(
          page === 'starred' ? 'No starred recordings' : 'No recordings here yet.',
          page === 'starred'
            ? 'Star any recording to preserve a verified copy, even after the original archive expires.'
            : 'Try different filters. New classifications appear as recordings are processed.',
          page === 'starred' ? 'star' : 'film',
        ))
  );
}
let deliveryDays = 30;

function deliverySummary(counts) {
  const { delivery, false_alarm, unreviewed } = counts;
  const reviewed = delivery + false_alarm;
  const precision = reviewed
    ? (delivery / reviewed).toLocaleString('en-GB', { style: 'percent', maximumFractionDigits: 1 })
    : '—';
  return [
    stat('Confirmed deliveries', delivery, 'Marked as a delivery'),
    stat('False alarms', false_alarm, 'Marked as not a delivery'),
    stat('Unreviewed', unreviewed, 'Review is optional'),
    stat(
      'Precision',
      precision,
      reviewed ? `${delivery} of ${reviewed} reviewed` : 'No reviews yet',
    ),
  ].join('');
}

function deliveryPager({ counts, page_size }) {
  const total = counts.delivery + counts.false_alarm + counts.unreviewed;
  const pages = Math.ceil(total / page_size);
  if (pages <= 1 && pageNo === 0) return '';
  return `<div class="pager">
    <button class="button" id="prev-page" ${pageNo === 0 ? 'disabled' : ''}>Previous</button>
    <span>Page ${pageNo + 1} of ${pages}</span>
    <button class="button" id="next-page" ${pageNo + 1 >= pages ? 'disabled' : ''}>Next</button>
  </div>`;
}

async function deliveryPage() {
  const viewer = overview.role === 'viewer';
  const [history, jobs] = await Promise.all([
    api(`events/history?days=${deliveryDays}&page=${pageNo}`),
    viewer ? [] : api(`delivery-jobs?days=${deliveryDays}`),
  ]);
  const events = history.items;
  const enabled = cams.some((c) => c.settings.delivery);
  const period = `<div class="delivery-range" role="group" aria-label="Delivery history period">
    ${[7, 30, 90].map((d) => `<button type="button" data-days="${d}" aria-pressed="${d === deliveryDays}">${d} days</button>`).join('')}
  </div>`;
  return (
    `<div class="section-row delivery-header"><h2>Last ${deliveryDays} days</h2>${period}</div>
     <div class="stats delivery-summary" aria-live="polite">${deliverySummary(history.counts)}</div>
     <p class="precision-help">Precision is the share of reviewed alerts confirmed as deliveries. It excludes unreviewed alerts and cannot measure missed deliveries.</p>
     <div class="section-row"><h2>Delivery history</h2><span>${viewer ? 'View only' : enabled ? 'Detection enabled' : 'Detection off'}</span></div>` +
    (jobs.length
      ? `<details class="panel" style="margin-bottom:22px"><summary>Latest recording analyses (${jobs.length})</summary><p>Results include recordings that did not produce a delivery candidate. You can review inconclusive results if you suspect a missed delivery. Retrying may use up to two AWS image analyses within the existing limits.</p>${jobs.map((j) => `<div class="detail-row"><span>${esc(camName(j.camera))} · ${new Date(j.created * 1000).toLocaleString('en-GB')}<br>${esc(j.reason)}</span><strong>${esc({ unchanged: 'No persistent change', no_parcel: 'No parcel label found', inconclusive: 'Inconclusive', review: 'Candidate for review', processing: 'Processing', queued: 'Queued' }[j.state] || j.state)}</strong>${['inconclusive', 'no_parcel', 'unchanged'].includes(j.state) ? `<button class="button" data-retry-delivery="${j.id}">Retry analysis</button>` : ''}</div>`).join('')}</details>`
      : '') +
    (events.length
      ? `<div class="events-grid">${events.map((e) => `<article class="event-card" data-event="${e.id}"><div class="panel-heading"><div><h2>${esc(camName(e.camera))}</h2><p>${new Date(e.created * 1000).toLocaleString('en-GB')} · ${esc(e.reason)}</p></div><span class="badge ${e.status === 'delivery' ? '' : e.status === 'false_alarm' ? 'neutral' : 'amber'}">${esc({ delivery: 'Confirmed delivery', false_alarm: 'Not a delivery', unreviewed: 'Unreviewed' }[e.status] || e.status)}</span></div><div class="event-images"><div><small>BEFORE</small><img src="/api/events/${e.id}/before" alt="Before the change" loading="lazy"></div><div><small>AFTER</small><img src="/api/events/${e.id}/after" alt="After the change" loading="lazy"></div></div><div class="event-actions"><button class="button ${e.status === 'delivery' ? 'primary' : ''}" aria-pressed="${e.status === 'delivery'}" data-review="${e.id}" data-status="delivery">This was a delivery</button><button class="button ${e.status === 'false_alarm' ? 'primary' : ''}" aria-pressed="${e.status === 'false_alarm'}" data-review="${e.id}" data-status="false_alarm">Not a delivery</button><button class="text-button" data-review="${e.id}" data-status="unreviewed">Reset review</button></div></article>`).join('')}</div>`
      : empty(
          'No delivery alerts in this period',
          viewer || enabled
            ? 'Alerts will appear here with before and after images.'
            : 'Enable delivery detection in System settings to start monitoring.',
          'box',
        )) +
    deliveryPager(history)
  );
}
function objectControls(c) {
  return `<section data-feature-page="objects" hidden><div class="setting-row"><div><strong>Object detection</strong><small>Detect selected categories across the entire image.<br>Independent of the delivery zone. No notifications.</small></div><button class="switch" role="switch" aria-label="Object detection for ${esc(c.name)}" aria-checked="${c.settings.object_detection}" data-toggle="object_detection"></button></div><div data-feature-details="object_detection" ${c.settings.object_detection ? '' : 'hidden'}><fieldset class="object-categories"><legend>Detect</legend>${[
    ['people', 'People'],
    ['vehicles', 'Vehicles'],
    ['animals', 'Animals'],
  ]
    .map(
      ([value, label]) =>
        `<label><input type="checkbox" data-category value="${value}" ${c.settings.object_categories.includes(value) ? 'checked' : ''}>${label}</label>`,
    )
    .join(
      '',
    )}</fieldset><button class="button" data-save-categories>Save categories</button><p class="zone-help" style="margin-top:16px">Events include a snapshot with detected objects outlined. Images are kept for 30 days. A stationary object does not generate repeated events; this is not continuous object tracking.</p><p class="feature-status" data-object-status>${esc(c.object_status?.message || 'Waiting for detection worker')}</p><a class="button" href="#objects" data-view-objects>View detections</a></div></section>`;
}
function cameraFeatures(c) {
  return `<div class="camera-features" data-settings="${c.id}">${objectControls(c)}<section data-feature-page="delivery"><div class="setting-row"><div><strong>Delivery detection</strong><small>Compares the start and end of new recordings, then checks changed scenes for parcels with AWS Rekognition.<br>Experimental: review results manually; configured ntfy alerts are sent after a parcel candidate is saved.</small></div><button class="switch" role="switch" aria-label="Delivery detection for ${esc(c.name)}" aria-checked="${c.settings.delivery}" data-toggle="delivery"></button></div><div data-feature-details="delivery" ${c.settings.delivery ? '' : 'hidden'}><div class="zone-editor" data-zone="${c.id}" role="img" aria-label="Delivery zone. Drag to select the delivery area."><img ${c.settings.delivery ? 'src' : 'data-src'}="/api/cameras/${c.id}/snapshot" alt="${esc(c.name)} delivery zone"><div class="zone-box" style="left:${c.settings.roi[0] * 100}%;top:${c.settings.roi[1] * 100}%;width:${c.settings.roi[2] * 100}%;height:${c.settings.roi[3] * 100}%"><span>DELIVERY ZONE</span></div></div><p class="zone-help">Drag a rectangle over the delivery area. Or adjust the four percentage fields below.</p><div class="zone-fields" style="display:grid;grid-template-columns:repeat(4,1fr);gap:6px">${['Left', 'Top', 'Width', 'Height'].map((label, i) => `<label style="font-size:10px">${label} %<input data-roi="${i}" aria-label="${label} percentage" type="number" min="0" max="100" step="1" value="${Math.round(c.settings.roi[i] * 100)}" style="width:100%;padding:8px 5px;margin-top:5px"></label>`).join('')}</div><button class="button" data-save-zone style="margin-top:12px">Save delivery zone</button><div class="feature-status">${esc(c.worker_status.message || 'Disabled')}<br>Only new completed recordings are analysed. Unstable views are inconclusive; AWS calls are capped.</div></div></section>
 <section data-feature-page="timelapse" hidden><div class="setting-row"><div><strong>Timelapse capture</strong><small>Save low-resolution frames locally.<br>Assemble each completed day into a video.</small></div><button class="switch" role="switch" aria-label="Timelapse for ${esc(c.name)}" aria-checked="${c.settings.timelapse}" data-toggle="timelapse"></button></div><div data-feature-details="timelapse" ${c.settings.timelapse ? '' : 'hidden'}><div class="field-row"><label for="interval-${c.id}">Capture interval</label><select id="interval-${c.id}" data-interval>${[60, 180, 300, 600].map((n) => `<option value="${n}" ${n === c.settings.interval ? 'selected' : ''}>Every ${n / 60} minute${n === 60 ? '' : 's'}</option>`).join('')}</select></div><div class="timelapse-schedule"><label>Start time<input type="time" data-start-time value="${esc(c.settings.timelapse_start)}" required aria-label="Timelapse start time for ${esc(c.name)}"></label><label>End time<input type="time" data-end-time value="${esc(c.settings.timelapse_end)}" required aria-label="Timelapse end time for ${esc(c.name)}"></label></div><p class="zone-help">${esc(overview.timezone || 'Server local time')} · Equal start and end times capture all day. An end time before the start continues overnight.</p><button class="button" data-save-schedule>Save schedule</button><p class="zone-help" style="margin-top:14px">Completed timelapses are kept for 90 days. New capture pauses if available storage falls below 5 GiB.</p></div></section></div>`;
}
async function settingsPage() {
  const [retired, aws] = await Promise.all([api('cameras/retired'), api('settings/rekognition')]);
  $('#heading-actions').innerHTML =
    '<button class="button primary" id="add-camera">Add camera</button>';
  return `${rekognitionPanel(aws)}<h2 style="margin:24px 0">Cameras</h2><div class="settings-grid">${cams.map((c) => `<section class="settings-card"><div class="settings-card-header"><h2>${esc(c.name)}</h2><div class="camera-management">${c.management_url ? `<a class="text-button" href="${esc(c.management_url)}" target="_blank" rel="noopener noreferrer">Manage ↗</a>` : ''}<button class="icon-button" data-edit-camera="${c.id}" aria-label="Settings for ${esc(c.name)}" title="Camera settings">${icon('settings')}</button></div></div><div class="settings-body"><div class="detail-row"><span>Archive ID</span><code>${esc(c.archive_name)}</code></div><div class="detail-row"><span>Delivery detection</span><strong>${c.settings.delivery ? 'Enabled' : 'Disabled'}</strong></div><div class="detail-row"><span>Object detection</span><strong>${c.settings.object_detection ? 'Enabled' : 'Disabled'}</strong></div><div class="detail-row"><span>Timelapse</span><strong>${c.settings.timelapse ? 'Enabled' : 'Disabled'}</strong></div><div class="detail-row"><span>Capture schedule</span><strong>${c.settings.timelapse_start === c.settings.timelapse_end ? 'All day' : esc(c.settings.timelapse_start) + '–' + esc(c.settings.timelapse_end)}</strong></div><div class="detail-row"><span>Capture interval</span><strong>${c.settings.interval / 60} minutes</strong></div></div></section>`).join('')}</div><p class="settings-footnote">Schedules use ${esc(overview.timezone || 'server local time')}. Timelapse and detection settings apply independently to each camera.</p>${!cams.length ? empty('No registered cameras', 'Add a camera using its RTSP connection details.', 'camera') : ''}${retired.length ? `<section class="panel retired-panel"><h2>Deregistered cameras</h2><p>Recordings are retained. Restore a camera to use it again.</p>${retired.map((c) => `<div class="detail-row"><strong>${esc(c.name)}</strong><button class="button" data-restore-camera="${c.id}">Restore</button></div>`).join('')}</section>` : ''}`;
}
function storagePage() {
  const age = overview.worker.heartbeat ? Date.now() / 1000 - overview.worker.heartbeat : Infinity;
  return `<div class="storage-grid"><section class="panel"><div class="panel-heading"><h2>System disk</h2>${icon('drive')}</div><div class="stat-value">${bytes(overview.disk.free)} <small>available</small></div>${storageBar()}<div class="detail-row"><span>Total filesystem capacity</span><strong>${bytes(overview.disk.total)}</strong></div><div class="detail-row"><span>Protected recording copies</span><strong>${bytes(overview.protected_bytes)}</strong></div><p style="margin-top:14px;font-size:11px">This disk is shared with recordings, Docker, and monitoring. Filesystem reserves account for differences between capacity and usable space.</p></section><section class="panel"><div class="panel-heading"><h2>Starred recordings</h2>${icon('star')}</div><div class="stat-value">${overview.starred} <small>starred recordings</small></div><p>Every star is backed by a separate, verified copy. The archive cleanup service cannot reach these files.</p><div class="detail-row"><span>Automatic deletion of protected copies</span><strong>Never</strong></div><div class="detail-row"><span>Removing a star</span><strong>Automatic cleanup after 24 hours</strong></div><a class="button" href="#starred" style="margin-top:15px">View starred recordings →</a></section>
 <section class="panel"><h2>Recording retention</h2><p style="margin-top:8px">The web service reads the archive without deleting original recordings. Check the settings of your recorder or retention service for its cleanup policy.</p></section>
 <section class="panel"><h2>Recording activity</h2>${(overview.recording_health || []).map((c) => `<div class="detail-row"><span>${esc(c.camera)}</span><strong>${c.latest ? niceDate(c.latest) + ' · ' + niceTime(c.latest) : 'No recordings received'}</strong></div>`).join('')}<p>A quiet camera may have no recent recordings. This shows the latest archived recording, not a connection test.</p></section>
 <section class="panel"><h2>Maintenance</h2><div class="detail-row"><span>Last run</span><strong>${overview.maintenance?.updated ? new Date(overview.maintenance.updated * 1000).toLocaleString('en-GB') : 'Not reporting'}</strong></div>${[
   ['ftp_cleanup', 'FTP image cleanup'],
   ['evidence_cleanup', 'Delivery evidence cleanup'],
   ['metadata_backup', 'Metadata backup'],
 ]
   .map(
     ([k, label]) =>
       `<div class="detail-row"><span>${label}</span><strong>${overview.maintenance?.[k]?.ok ? 'Completed' : overview.maintenance?.[k] ? 'Failed' : 'Not reporting'}</strong></div>`,
   )
   .join(
     '',
   )}<p>FTP images and delivery evidence: 90 days. Daily metadata backups: 14 days on this disk. Video files are not backed up.</p></section>
 <section class="panel"><h2>Deployment status</h2><div class="detail-row"><span>Archive access</span><strong>Read only</strong></div><div class="detail-row"><span>Local review worker</span><strong>${age < 120 ? 'Connected' : 'Not reporting'}</strong></div><div class="detail-row"><span>Delivery notifications</span><strong>${overview.notifications?.configured ? (overview.notifications?.last_error ? 'ntfy · send failed' : 'ntfy · enabled') : 'ntfy · not configured'}</strong></div><div class="detail-row"><span>Parcel analysis</span><strong>AWS Rekognition · capped usage</strong></div><div class="detail-row"><span>AWS image analyses</span><strong>${overview.parcel_usage?.daily || 0} / ${overview.parcel_usage?.daily_limit || 20} today · ${overview.parcel_usage?.monthly || 0} / ${overview.parcel_usage?.monthly_limit || 100} this month</strong></div><div class="detail-row"><span>Last archive scan</span><strong>${overview.last_scan ? new Date(overview.last_scan * 1000).toLocaleTimeString('en-GB') : 'Starting…'}</strong></div><p style="margin-top:15px;font-size:11px">The web application mounts the recording archive read-only.</p></section>${
   overview.pairing_required === false
     ? ''
     : `<section class="panel"><h2>Device access</h2><p style="margin:10px 0 17px">Generate a single-use pairing code for an Android phone, tablet, or another browser. It expires in 15 minutes.</p><label for="pair-role">Device access level</label>
<select id="pair-role"><option value="viewer">Viewer — watch and download</option><option value="admin">Administrator — full control</option></select>
<p>Administrators can change cameras, configure cloud services and pair new devices. A new code replaces the previous unused code.</p>
<button class="button" id="new-code">Generate pairing code</button><div id="new-code-result"></div></section>`
 }</div>`;
}
function play(url, title, id = null) {
  $('#player-title').textContent = title;
  $('#player-label').textContent = 'RECORDING';
  $('#player-body').innerHTML = `<video controls autoplay playsinline src="${url}"></video>`;
  $('#player-actions').innerHTML =
    id && overview.role !== 'viewer'
      ? `<span id="player-star-note">Loading recording status…</span><button class="button" id="player-star" disabled>${icon('star')} Loading…</button>`
      : '<span>Locally stored footage</span>';
  $('#player-actions').insertAdjacentHTML(
    'beforeend',
    `<a class="button" href="${esc(url)}?download=true" download>${icon('download')} Download</a>`,
  );
  $('#player-dialog').showModal();
  if (!id || overview.role === 'viewer') return;
  const button = $('#player-star'),
    note = $('#player-star-note');
  let starred = false;
  const update = (r) => {
    starred = r.starred;
    button.disabled = false;
    button.classList.toggle('starred', starred);
    button.setAttribute('aria-pressed', String(starred));
    button.innerHTML = icon('star') + (starred ? ' Starred' : ' Star recording');
    note.textContent = starred
      ? 'Starred. This recording is protected from automatic deletion.'
      : r.protected
        ? 'Not starred. Eligible for automatic cleanup.'
        : 'Star this recording to protect from deletion';
  };
  api(`recordings/${id}`)
    .then((r) => {
      if (button.isConnected) update(r);
    })
    .catch((e) => {
      if (note.isConnected) note.textContent = e.message;
    });
  button.onclick = async () => {
    const enabled = !starred;
    button.disabled = true;
    try {
      const r = await api(`recordings/${id}/star`, {
        method: 'PUT',
        body: JSON.stringify({ enabled }),
      });
      if (button.isConnected) update(r);
      const card = document.querySelector(`[data-star="${id}"]`);
      if (card) {
        card.classList.toggle('starred', r.starred);
        card.dataset.enabled = String(!r.starred);
        card.setAttribute('aria-pressed', String(r.starred));
        card.setAttribute(
          'aria-label',
          r.starred ? 'Remove star from recording' : 'Star and protect recording',
        );
      }
      const count = $('#star-count');
      count.textContent = Math.max(0, Number(count.textContent) + (r.starred ? 1 : -1));
      toast(
        r.starred
          ? 'Recording starred and protected.'
          : 'Star removed. The protected copy is retained.',
      );
    } catch (e) {
      toast(e.message, true);
      button.disabled = false;
    }
  };
}
async function saveCamera(cam, settings) {
  await api(`cameras/${cam.id}/settings`, { method: 'PUT', body: JSON.stringify(settings) });
  cam.settings = settings;
  toast('Camera settings saved.');
}
function freezeLiveFrame(media) {
  const player = media.querySelector('camera-player'),
    video = player?.video;
  let frame = null;
  if (video?.readyState >= 2 && video.videoWidth && video.videoHeight) {
    try {
      frame = document.createElement('canvas');
      frame.className = 'live-frozen-frame';
      frame.width = video.videoWidth;
      frame.height = video.videoHeight;
      frame.setAttribute('role', 'img');
      frame.setAttribute('aria-label', 'Last camera image · live view paused');
      frame.getContext('2d').drawImage(video, 0, 0, frame.width, frame.height);
      media.append(frame);
    } catch {
      frame?.remove();
      frame = null;
    }
  }
  player?.remove();
  const tag = media.querySelector('.live-tag');
  tag.classList.remove('playing');
  tag.innerHTML = '<span class="dot"></span>PAUSED';
  if (!frame)
    media.insertAdjacentHTML(
      'beforeend',
      '<div class="live-paused">Paused · no frame available</div>',
    );
}
function bindPage() {
  document.querySelectorAll('.delivery-range [data-days]').forEach((button) => {
    button.onclick = () => {
      const next = Number(button.dataset.days);
      if (next === deliveryDays) return;
      deliveryDays = next;
      pageNo = 0;
      render();
    };
  });
  bindRekognition();
  document.querySelectorAll('[data-recording-image]').forEach(
    (b) =>
      (b.onclick = () => {
        const id = b.dataset.recordingImage;
        $('#player-title').textContent = b.dataset.title;
        $('#player-label').textContent = 'DETECTION IMAGE';
        $('#player-body').innerHTML =
          `<img class="enlarged-object" src="/api/recordings/${id}/detection-preview" alt="${esc(b.dataset.title)}">`;
        $('#player-actions').innerHTML =
          '<button class="button" id="recording-image-play">Play recording</button>';
        $('#recording-image-play').onclick = () =>
          play(`/api/recordings/${id}/video`, b.dataset.title, id);
        $('#player-dialog').showModal();
      }),
  );

  document.querySelectorAll('[data-filter-category]').forEach(
    (b) =>
      (b.onchange = () => {
        filterCategories = [...document.querySelectorAll('[data-filter-category]:checked')].map(
          (x) => x.value,
        );
        pageNo = 0;
        render();
      }),
  );
  document.querySelectorAll('[data-object-image]').forEach(
    (b) =>
      (b.onclick = async () => {
        const id = b.dataset.objectImage;
        $('#player-title').textContent = b.dataset.title;
        $('#player-label').textContent = 'DETECTION SNAPSHOT';
        $('#player-body').innerHTML =
          `<img class="enlarged-object" src="/api/object-events/${id}/image" alt="${esc(b.dataset.title)}">`;
        $('#player-actions').innerHTML = '<span>Checking recording…</span>';
        const marker = $('#player-actions').firstElementChild;
        $('#player-dialog').showModal();
        try {
          const r = await api(`object-events/${id}/recording`);
          if (!marker.isConnected || !$('#player-dialog').open) return;
          if (r.recording_id) {
            $('#player-actions').innerHTML =
              '<button class="button" id="snapshot-video">Play recording</button>';
            $('#snapshot-video').onclick = () =>
              play(`/api/recordings/${r.recording_id}/video`, b.dataset.title, r.recording_id);
          } else
            marker.textContent =
              r.status === 'pending'
                ? 'Recording is not ready to play yet. Try again shortly.'
                : 'No archived recording covers this snapshot time.';
        } catch (e) {
          if (marker.isConnected)
            marker.textContent = 'Could not check the recording. Please try again.';
        }
      }),
  );
  document.querySelectorAll('[data-event-video]').forEach(
    (b) =>
      (b.onclick = async () => {
        b.disabled = true;
        try {
          const r = await api(`object-events/${b.dataset.eventVideo}/recording`);
          if (r.recording_id)
            play(`/api/recordings/${r.recording_id}/video`, b.dataset.title, r.recording_id);
          else
            toast(
              r.status === 'pending'
                ? 'Recording is not ready yet. Try again shortly.'
                : 'No archived recording covers this snapshot time.',
            );
        } catch (e) {
          toast(e.message, true);
        } finally {
          b.disabled = false;
        }
      }),
  );

  document.querySelectorAll('[data-retry-delivery]').forEach(
    (b) =>
      (b.onclick = async () => {
        b.disabled = true;
        try {
          await api(`delivery-jobs/${b.dataset.retryDelivery}/retry`, { method: 'POST' });
          b.textContent = 'Queued';
        } catch (e) {
          b.disabled = false;
          toast(e.message, true);
        }
      }),
  );

  const pause = $('#pause-live');
  if (pause)
    pause.onclick = () => {
      const paused = pause.getAttribute('aria-pressed') !== 'true';
      pause.setAttribute('aria-pressed', String(paused));
      pause.textContent = paused ? 'Resume live view' : 'Pause live view';
      if (paused && $('#player-dialog').open) $('#player-dialog').close();
      document.querySelectorAll('.camera-card').forEach((card) => {
        const media = card.querySelector('.camera-media'),
          hd = card.querySelector('[data-live]');
        hd.disabled = paused;
        if (paused) {
          freezeLiveFrame(media);
        } else {
          media.querySelector('.live-paused')?.remove();
          media.querySelector('.live-frozen-frame')?.remove();
          const player = document.createElement('camera-player');
          player.dataset.cam = hd.dataset.live;
          media.append(player);
        }
      });
      if (!paused) startPlayers();
    };

  startPlayers();
  if ($('#add-camera')) $('#add-camera').onclick = () => openRegistration();
  document.querySelectorAll('[data-edit-camera]').forEach(
    (b) =>
      (b.onclick = async () => {
        b.disabled = true;
        try {
          const c = await api(`cameras/${b.dataset.editCamera}/connection`);
          openRegistration(c);
        } catch (e) {
          toast(e.message, true);
        } finally {
          b.disabled = false;
        }
      }),
  );
  document
    .querySelectorAll('[data-remove-camera]')
    .forEach(
      (b) =>
        (b.onclick = () => openDeregistration(cams.find((c) => c.id === b.dataset.removeCamera))),
    );
  document.querySelectorAll('[data-restore-camera]').forEach(
    (b) =>
      (b.onclick = async () => {
        b.disabled = true;
        try {
          await api(`cameras/${b.dataset.restoreCamera}/restore`, { method: 'POST' });
          await render();
          toast('Camera restored.');
        } catch (e) {
          toast(e.message, true);
          b.disabled = false;
        }
      }),
  );
  document
    .querySelectorAll('[data-play]')
    .forEach(
      (b) =>
        (b.onclick = () =>
          play(`/api/recordings/${b.dataset.play}/video`, b.dataset.title, b.dataset.play)),
    );
  document
    .querySelectorAll('[data-newvideo]')
    .forEach((b) => (b.onclick = () => play(b.dataset.newvideo, b.dataset.title)));
  document.querySelectorAll('[data-live]').forEach(
    (b) =>
      (b.onclick = () => {
        const c = cams.find((c) => c.id === b.dataset.live);
        $('#player-title').textContent = c.name;
        $('#player-label').textContent = 'LIVE · HIGH QUALITY';
        $('#player-body').innerHTML =
          `<camera-player data-cam="${c.id}" data-quality="main"></camera-player>`;
        $('#player-actions').innerHTML = '<span>Live video</span>';
        $('#player-dialog').showModal();
        startPlayers();
      }),
  );
  document.querySelectorAll('[data-star]').forEach(
    (b) =>
      (b.onclick = async () => {
        b.disabled = true;
        const enabled = b.dataset.enabled === 'true';
        try {
          await api(`recordings/${b.dataset.star}/star`, {
            method: 'PUT',
            body: JSON.stringify({ enabled }),
          });
          toast(
            enabled
              ? 'Verified copy saved. This recording is protected.'
              : 'Star removed. Automatic cleanup resumes after 24 hours.',
          );
          render();
        } catch (e) {
          toast(e.message, true);
          b.disabled = false;
        }
      }),
  );
  if ($('#camera-filter'))
    $('#camera-filter').onchange = (e) => {
      filterCam = e.target.value;
      pageNo = 0;
      render();
    };
  if ($('#date-filter'))
    $('#date-filter').onchange = (e) => {
      filterDate = e.target.value;
      pageNo = 0;
      render();
    };
  if ($('#clear-filters'))
    $('#clear-filters').onclick = () => {
      filterCam = '';
      filterDate = '';
      filterCategories = [];
      pageNo = 0;
      render();
    };
  if ($('#prev-page'))
    $('#prev-page').onclick = () => {
      pageNo--;
      render();
    };
  if ($('#next-page'))
    $('#next-page').onclick = () => {
      pageNo++;
      render();
    };
  const summary = $('.delivery-summary');
  let refresh = 0;
  document.querySelectorAll('[data-review]').forEach(
    (b) =>
      (b.onclick = async () => {
        const card = b.closest('.event-card'),
          buttons = card.querySelectorAll('[data-review]');
        buttons.forEach((x) => (x.disabled = true));
        try {
          await api(`events/${b.dataset.review}`, {
            method: 'PUT',
            body: JSON.stringify({ status: b.dataset.status }),
          });
          const labels = {
            delivery: 'Confirmed delivery',
            false_alarm: 'Not a delivery',
            unreviewed: 'Unreviewed',
          };
          const badge = card.querySelector('.badge');
          badge.textContent = labels[b.dataset.status];
          badge.className =
            'badge ' +
            (b.dataset.status === 'unreviewed'
              ? 'amber'
              : b.dataset.status === 'false_alarm'
                ? 'neutral'
                : '');
          buttons.forEach((x) => {
            const selected =
              x.dataset.status === b.dataset.status && x.dataset.status !== 'unreviewed';
            x.classList.toggle('primary', selected);
            if (x.dataset.status !== 'unreviewed') x.setAttribute('aria-pressed', String(selected));
          });
          toast('Review saved. ' + labels[b.dataset.status] + '.');
          if (summary?.isConnected) {
            const request = ++refresh;
            try {
              const { counts } = await api(`events/history?days=${deliveryDays}&page=${pageNo}`);
              if (request === refresh && summary.isConnected)
                summary.innerHTML = deliverySummary(counts);
            } catch {
              if (request === refresh && summary.isConnected)
                toast('Review saved. Reload to refresh statistics.', true);
            }
          }
        } catch (e) {
          toast(e.message, true);
        } finally {
          buttons.forEach((x) => (x.disabled = false));
        }
      }),
  );
  if ($('#new-code'))
    $('#new-code').onclick = async () => {
      try {
        const r = await api('pairing-code?role=' + $('#pair-role').value, { method: 'POST' });
        $('#new-code-result').innerHTML =
          `<div class="pair-code">${esc(r.code)}</div><p style="margin-top:10px;font-size:11px">Open ${esc(location.origin)} on your other device. Valid for 15 minutes, once only.</p>`;
      } catch (e) {
        toast(e.message, true);
      }
    };
  document.querySelectorAll('img').forEach(
    (img) =>
      (img.onerror = () => {
        img.style.opacity = '0';
        img.alt = 'Preview unavailable';
      }),
  );
}
$('#pair-dialog').addEventListener('cancel', (e) => e.preventDefault());
$('#pair-form').onsubmit = async (e) => {
  e.preventDefault();
  $('#pair-error').textContent = '';
  const b = e.target.querySelector('button');
  b.disabled = true;
  try {
    await api('pair', {
      method: 'POST',
      body: JSON.stringify({ code: $('#pair-code').value.trim() }),
    });
    $('#pair-code').value = '';
    $('#pair-dialog').close();
    await render();
  } catch (err) {
    $('#pair-error').textContent = err.message;
  } finally {
    b.disabled = false;
  }
};
function closePlayer() {
  $('#player-dialog').close();
  $('#player-body').innerHTML = '';
}
$('#close-player').onclick = closePlayer;
$('#player-dialog').addEventListener('close', () => {
  $('#player-body').innerHTML = '';
  if (['recordings', 'starred', 'timelapses'].includes(page)) render();
});
const themeButton = $('#theme-toggle');
function updateThemeButton() {
  const dark = document.documentElement.dataset.theme === 'dark';
  themeButton.setAttribute('aria-pressed', String(dark));
  themeButton.innerHTML = icon(dark ? 'sun' : 'moon');
  themeButton.title = dark ? 'Switch to light mode' : 'Switch to dark mode';
}
themeButton.onclick = () => {
  const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  window.watchtowerTheme.apply(theme);
  try {
    localStorage.setItem('watchtower-theme', theme);
  } catch {}
  updateThemeButton();
};
window.addEventListener('watchtower-theme-change', updateThemeButton);
updateThemeButton();
$('#logout').onclick = async () => {
  try {
    await api('logout', { method: 'POST' });
    location.reload();
  } catch (e) {
    toast(e.message, true);
  }
};
window.addEventListener('hashchange', () => {
  pageNo = 0;
  filterCam = '';
  filterDate = '';
  render();
});
function clock() {
  $('#clock').textContent =
    new Date().toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' }) +
    '  ·  ' +
    new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
}
clock();
setInterval(clock, 30000);
render();

function registrationDialog(title, body) {
  let dialog = $('#registration-dialog');
  if (dialog) dialog.remove();
  dialog = document.createElement('dialog');
  dialog.id = 'registration-dialog';
  dialog.innerHTML = `<div class="dialog-bar"><h2>${title}</h2><button class="icon-button" data-close aria-label="Close camera management">✕</button></div><div class="registration-body">${body}</div>`;
  document.body.append(dialog);
  dialog.querySelector('[data-close]').onclick = () => dialog.close();
  dialog.addEventListener('close', () => dialog.remove());
  dialog.showModal();
  return dialog;
}
function saveFeedback(button, scope) {
  const label = button.textContent;
  let version = 0,
    saved = false,
    pending = false;
  const refresh = () => {
    button.textContent = saved ? 'Saved' : label;
    button.classList.toggle('saved', saved);
    button.disabled = pending || saved;
  };
  const dirty = () => {
    version++;
    saved = false;
    refresh();
  };
  scope.addEventListener('input', dirty);
  scope.addEventListener('change', dirty);
  return {
    dirty,
    refresh,
    markSaved: () => {
      saved = true;
      refresh();
    },
    run: async (action) => {
      const started = version;
      pending = true;
      refresh();
      try {
        await action();
        saved = started === version;
      } finally {
        pending = false;
        refresh();
      }
    },
  };
}
function openRegistration(camera = null) {
  const editing = !!camera;
  const dialog = registrationDialog(
    editing ? esc(camera.name) + ' settings' : 'Add camera',
    `<p>${editing ? 'Update the camera name and connection details. Recordings and feature settings are preserved.' : 'Enable RTSP on the camera, then enter its stream address. H.264 video is recommended for browser playback.'}</p>
 <form id="registration-form" autocomplete="off">
 <label>Camera name<input name="name" required maxlength="80" placeholder="e.g. Garage" value="${esc(camera?.name || '')}"></label>
 <label>Main stream URL<input name="main_url" required placeholder="rtsp://192.0.2.20:554/stream1" spellcheck="false" autocapitalize="none" value="${esc(camera?.main_url || '')}"></label>
 <label>Substream URL <span>(optional)</span><input name="sub_url" placeholder="rtsp://192.0.2.20:554/stream2" spellcheck="false" autocapitalize="none" value="${esc(camera?.sub_url || '')}"></label>
 <p class="field-help">Leave the substream blank to use the main stream in the overview. Enter credentials separately below.</p>
 <div class="credential-fields"><label>Username<input name="username" autocomplete="off" spellcheck="false" autocapitalize="none" value="${esc(camera?.username || '')}"></label>${editing ? `<label>Password action<select name="password_mode"><option value="keep">Keep saved password</option><option value="replace">Replace password</option><option value="clear">Clear saved password</option></select></label>` : ''}</div>
 <label ${editing ? 'hidden' : ''} id="camera-password-field">${editing ? 'New password' : 'Password'}<input name="password" type="password" autocomplete="new-password"></label>
 <div class="management-url-field"><div class="management-url-heading"><label for="management-url">Management URL <span>(optional)</span></label><button class="text-button autofill-link" type="button" id="autofill-management">Autofill from RTSP URL</button></div><input id="management-url" name="management_url" type="url" placeholder="https://192.0.2.20" spellcheck="false" autocapitalize="none" value="${esc(camera?.management_url || '')}"></div>
 <p class="field-help">${editing ? 'Saved passwords are never displayed. These changes apply to this system only.' : 'Connection details are stored on this server. Registration enables live viewing. Recording ingestion must be configured separately; delivery review and timelapses start disabled.'}</p>
 <p id="registration-result" role="status"></p>
 <div class="registration-actions"><button class="button" type="button" id="test-camera">Test connection</button><button class="button primary" type="submit">${editing ? 'Save changes' : 'Register camera'}</button></div></form>`,
  );
  if (editing) {
    const cam = cams.find((c) => c.id === camera.id);
    dialog.classList.add('camera-edit-dialog');
    const body = dialog.querySelector('.registration-body');
    body.insertAdjacentHTML(
      'afterbegin',
      '<nav class="edit-tabs" aria-label="Camera settings sections"><button class="button primary" type="button" data-edit-tab="connection" aria-pressed="true">Camera settings</button><button class="button" type="button" data-edit-tab="delivery" aria-pressed="false">Delivery detection</button><button class="button" type="button" data-edit-tab="objects" aria-pressed="false">Object detection</button><button class="button" type="button" data-edit-tab="timelapse" aria-pressed="false">Timelapse</button></nav>',
    );
    const intro = body.querySelector('p');
    intro.hidden = true;
    body.insertAdjacentHTML(
      'beforeend',
      cameraFeatures(cam) +
        '<div class="edit-footer"><button class="button danger" data-deregister>Deregister camera</button><button class="button" data-done>Done</button></div>',
    );
    const connection = dialog.querySelector('form'),
      features = body.querySelector('.camera-features');
    connection.hidden = false;
    features.hidden = true;
    body.querySelectorAll('[data-edit-tab]').forEach(
      (button) =>
        (button.onclick = () => {
          const selected = button.dataset.editTab;
          features.hidden = selected === 'connection';
          connection.hidden = selected !== 'connection';
          features
            .querySelectorAll('[data-feature-page]')
            .forEach((p) => (p.hidden = p.dataset.featurePage !== selected));
          body.querySelectorAll('[data-edit-tab]').forEach((b) => {
            b.classList.toggle('primary', b === button);
            b.setAttribute('aria-pressed', String(b === button));
          });
        }),
    );
    body.querySelector('[data-deregister]').onclick = () => {
      dialog.close();
      openDeregistration(cam);
    };
    body.querySelector('[data-done]').onclick = () => dialog.close();
    dialog.addEventListener('close', () => {
      if (page === 'settings') render();
    });
    bindFeatures(body);
  }
  const form = dialog.querySelector('form'),
    result = dialog.querySelector('#registration-result');
  const feedback = saveFeedback(form.querySelector('[type=submit]'), form);
  const managementSuggestion = () => {
    try {
      const url = new URL(form.elements.main_url.value.trim());
      return ['rtsp:', 'rtsps:'].includes(url.protocol) && url.hostname
        ? 'https://' + url.hostname
        : '';
    } catch {
      return '';
    }
  };
  const updateManagementHint = () => {
    form.elements.management_url.placeholder = managementSuggestion() || 'https://camera-address';
  };
  form.elements.main_url.addEventListener('input', updateManagementHint);
  updateManagementHint();
  dialog.querySelector('#autofill-management').onclick = () => {
    const url = managementSuggestion();
    if (!url) {
      result.textContent = 'Enter a valid main RTSP URL first.';
      form.elements.main_url.focus();
      return;
    }
    form.elements.management_url.value = url;
    feedback.dirty();
    result.textContent = '';
    form.elements.management_url.focus();
  };
  const values = () => ({
    ...Object.fromEntries(new FormData(form)),
    ...(editing ? { revision: camera.revision } : {}),
  });
  const busy = (on) => {
    form.querySelectorAll('button,input,select').forEach((b) => (b.disabled = on));
    if (!on) feedback.refresh();
  };
  if (editing)
    form.elements.password_mode.onchange = () => {
      const replace = form.elements.password_mode.value === 'replace';
      dialog.querySelector('#camera-password-field').hidden = !replace;
      form.elements.password.required = replace;
      if (!replace) form.elements.password.value = '';
    };
  dialog.querySelector('#test-camera').onclick = async () => {
    if (!form.reportValidity()) return;
    const body = values();
    busy(true);
    result.textContent = 'Testing camera streams…';
    try {
      const r = await api(editing ? `cameras/${camera.id}/test` : 'cameras/test', {
        method: 'POST',
        body: JSON.stringify(body),
      });
      result.textContent = r.message;
    } catch (e) {
      result.textContent = e.message;
    } finally {
      busy(false);
    }
  };
  form.oninput = () => (result.textContent = '');
  form.onsubmit = async (e) => {
    e.preventDefault();
    const body = values();
    busy(true);
    try {
      const r = await api(editing ? `cameras/${camera.id}/connection` : 'cameras', {
        method: editing ? 'PUT' : 'POST',
        body: JSON.stringify(body),
      });
      if (editing) {
        camera.revision++;
        camera.name = body.name.trim();
        const cam = cams.find((c) => c.id === camera.id);
        cam.name = camera.name;
        cam.management_url = body.management_url.trim();
        dialog.querySelector('h2').textContent = camera.name + ' settings';
        form.elements.password.value = '';
        form.elements.password_mode.value = 'keep';
        form.elements.password.required = false;
        dialog.querySelector('#camera-password-field').hidden = true;
        result.textContent = '';
        busy(false);
        feedback.markSaved();
      } else {
        form.reset();
        dialog.close();
        await render();
      }
      toast(
        r.stream_pending
          ? 'Camera saved. The stream service is unavailable; reconnection will retry automatically.'
          : editing
            ? 'Camera updated.'
            : 'Camera registered.',
      );
    } catch (e) {
      result.textContent = e.message;
      busy(false);
    }
  };
}
function openDeregistration(cam) {
  const dialog = registrationDialog(
    'Deregister camera',
    `<p>Deregister <strong>${esc(cam.name)}</strong> from this system? Live viewing, delivery review, and timelapse capture will stop here. Existing recordings and starred copies are retained.</p><p class="field-help">Camera FTP uploads are configured separately. You can restore this camera from Camera settings.</p><div class="registration-actions"><button class="button" data-cancel>Cancel</button><button class="button danger" data-confirm>Deregister camera</button></div><p role="status" data-result></p>`,
  );
  dialog.querySelector('[data-cancel]').onclick = () => dialog.close();
  dialog.querySelector('[data-confirm]').onclick = async (e) => {
    e.target.disabled = true;
    try {
      await api(`cameras/${cam.id}`, { method: 'DELETE' });
      dialog.close();
      await render();
      toast('Camera deregistered. Recordings retained.');
    } catch (err) {
      dialog.querySelector('[data-result]').textContent = err.message;
      e.target.disabled = false;
    }
  };
}

function bindFeatures(root) {
  root.querySelectorAll('[data-settings]').forEach((card) => {
    const cam = cams.find((c) => c.id === card.dataset.settings);
    const deliveryToggle = card.querySelector('[data-toggle="delivery"]');
    if (!overview.rekognition?.registered && !cam.settings.delivery) {
      deliveryToggle.disabled = true;
      deliveryToggle.title = 'Register AWS Rekognition in System settings first';
      const hint = document.createElement('p');
      hint.className = 'zone-help';
      hint.textContent =
        'Register AWS Rekognition credentials in System settings to enable delivery detection.';
      deliveryToggle.closest('.setting-row').after(hint);
    }
    const categoriesFeedback = saveFeedback(
      card.querySelector('[data-save-categories]'),
      card.querySelector('[data-feature-page=objects]'),
    );
    const scheduleFeedback = saveFeedback(
      card.querySelector('[data-save-schedule]'),
      card.querySelector('[data-feature-page=timelapse]'),
    );
    const zoneFeedback = saveFeedback(
      card.querySelector('[data-save-zone]'),
      card.querySelector('[data-feature-page=delivery]'),
    );
    card.querySelector('[data-save-categories]').onclick = async (e) => {
      const categories = [...card.querySelectorAll('[data-category]:checked')].map((x) => x.value);
      if (!categories.length) {
        toast('Select at least one category.', true);
        return;
      }
      try {
        await categoriesFeedback.run(() =>
          saveCamera(cam, { ...cam.settings, object_categories: categories }),
        );
      } catch (err) {
        toast(err.message, true);
      }
    };
    card.querySelector('[data-view-objects]').onclick = () => root.closest('dialog').close();
    card.querySelectorAll('[data-toggle]').forEach(
      (b) =>
        (b.onclick = async () => {
          b.disabled = true;
          const setting = b.dataset.toggle;
          if (
            setting === 'delivery' &&
            !cam.settings.delivery &&
            !confirm(
              'Enable delivery review? Camera images including the area around your selected zone may be sent to AWS Rekognition and incur charges. If configured, ntfy receives the camera name, labels, and any separately enabled image or local link.',
            )
          ) {
            b.disabled = false;
            return;
          }
          try {
            await saveCamera(cam, { ...cam.settings, [setting]: !cam.settings[setting] });
            b.setAttribute('aria-checked', cam.settings[setting]);
            if (setting === 'object_detection')
              card.querySelector('[data-object-status]').textContent = cam.settings[setting]
                ? 'Waiting for detection worker'
                : 'Disabled';
            const details = card.querySelector(`[data-feature-details="${setting}"]`);
            if (details) {
              details.hidden = !cam.settings[setting];
              if (!details.hidden)
                details.querySelectorAll('img[data-src]').forEach((img) => {
                  img.src = img.dataset.src;
                  delete img.dataset.src;
                });
            }
          } catch (e) {
            toast(e.message, true);
          } finally {
            b.disabled = false;
          }
        }),
    );
    card.querySelector('[data-interval]').onchange = async (e) => {
      try {
        await saveCamera(cam, { ...cam.settings, interval: Number(e.target.value) });
      } catch (err) {
        toast(err.message, true);
        e.target.value = cam.settings.interval;
      }
    };
    card.querySelector('[data-save-schedule]').onclick = async (e) => {
      const start = card.querySelector('[data-start-time]'),
        end = card.querySelector('[data-end-time]');
      if (!start.reportValidity() || !end.reportValidity()) return;
      try {
        await scheduleFeedback.run(() =>
          saveCamera(cam, {
            ...cam.settings,
            timelapse_start: start.value,
            timelapse_end: end.value,
          }),
        );
      } catch (err) {
        toast(err.message, true);
      }
    };
    const reset = card.querySelector('[data-reset-reference]');
    if (reset)
      reset.onclick = async () => {
        reset.disabled = true;
        try {
          await api(`cameras/${cam.id}/reset-reference`, { method: 'POST' });
          toast('The next clear view will become the reference.');
        } catch (e) {
          toast(e.message, true);
        } finally {
          reset.disabled = false;
        }
      };
    const zone = card.querySelector('[data-zone]');
    if (!zone) return;
    const inputs = [...card.querySelectorAll('[data-roi]')],
      box = zone.querySelector('.zone-box');
    const draw = (roi) => {
      zoneFeedback.dirty();
      ['left', 'top', 'width', 'height'].forEach((key, i) => (box.style[key] = roi[i] * 100 + '%'));
      inputs.forEach((e, i) => (e.value = Math.round(roi[i] * 100)));
    };
    inputs.forEach(
      (e) =>
        (e.oninput = () => {
          const r = inputs.map((x) => Number(x.value) / 100);
          ['left', 'top', 'width', 'height'].forEach(
            (key, i) => (box.style[key] = r[i] * 100 + '%'),
          );
        }),
    );
    let start = null;
    const pos = (e) => {
      const r = zone.getBoundingClientRect();
      return [
        Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)),
        Math.max(0, Math.min(1, (e.clientY - r.top) / r.height)),
      ];
    };
    zone.onpointerdown = (e) => {
      start = pos(e);
      zone.setPointerCapture(e.pointerId);
    };
    zone.onpointermove = (e) => {
      if (!start) return;
      const p = pos(e);
      draw([
        Math.min(start[0], p[0]),
        Math.min(start[1], p[1]),
        Math.abs(p[0] - start[0]),
        Math.abs(p[1] - start[1]),
      ]);
    };
    zone.onpointerup = () => (start = null);
    zone.onpointercancel = () => (start = null);
    card.querySelector('[data-save-zone]').onclick = async () => {
      try {
        await zoneFeedback.run(() =>
          saveCamera(cam, { ...cam.settings, roi: inputs.map((e) => Number(e.value) / 100) }),
        );
      } catch (e) {
        toast(e.message, true);
      }
    };
  });
}

const categoryNames = { people: 'People', vehicles: 'Vehicles', animals: 'Animals' };
function categoryFilters() {
  return `<fieldset class="category-filters"><legend>Detected objects</legend>${Object.entries(
    categoryNames,
  )
    .map(
      ([value, label]) =>
        `<label><input type="checkbox" data-filter-category value="${value}" ${filterCategories.includes(value) ? 'checked' : ''}>${label}</label>`,
    )
    .join(
      '',
    )}<small>${filterCategories.length ? 'Matches any selected category' : 'All categories'}</small></fieldset>`;
}
async function objectsPage() {
  return await archivePage();
}

function rekognitionPanel(aws) {
  return `<section class="panel"><h2>AWS Rekognition</h2><p>Required for delivery detection. ${aws.registered ? 'Credentials registered. Enter a new key and secret below to replace them.' : 'Register your AWS access key, secret, and region to enable delivery detection.'}</p>
 <form id="rekognition-form" autocomplete="off">
 <div class="field-row"><label for="aws-key">Access key ID</label><input id="aws-key" name="access_key_id" type="password" autocomplete="new-password" required minlength="16" maxlength="128"></div>
 <div class="field-row"><label for="aws-secret">Secret access key</label><input id="aws-secret" name="secret_access_key" type="password" autocomplete="new-password" required minlength="40" maxlength="128"></div>
 <div class="field-row"><label for="aws-region">AWS region</label><input id="aws-region" name="region" value="${esc(aws.region)}" placeholder="us-east-1" required pattern="[a-z]{2}(-[a-z]+)+-[0-9]+"></div>
 <details><summary>Temporary credentials (optional)</summary><label for="aws-token">Session token</label><input id="aws-token" name="session_token" type="password" autocomplete="new-password"><p>Temporary credentials must be replaced when they expire.</p></details>
 <p class="field-help">Credentials are encrypted in the state database. Delivery review sends camera images to AWS. Registration does not test AWS permissions or make a billed request. Existing AWS call limits still apply.</p>
 <button class="button primary" type="submit">Save Rekognition credentials</button>
 ${aws.registered ? '<button class="button danger" type="button" id="remove-rekognition">Remove credentials and disable delivery detection</button>' : ''}
 <p id="aws-result" role="status"></p></form>
 <details style="margin-top:20px"><summary>AWS IAM policy and setup</summary><p>Create an IAM user with an access key, attach this policy, then enter the key, secret, and a Rekognition-supported region above. This policy allows the image label analysis used by delivery detection.</p>
 <textarea id="aws-policy" readonly aria-label="AWS IAM policy" rows="13" style="width:100%;font-family:monospace">${esc(JSON.stringify(aws.policy, null, 2))}</textarea>
 <button class="button" type="button" id="copy-aws-policy">Copy IAM policy</button>
 <a href="https://docs.aws.amazon.com/rekognition/latest/dg/security_iam_service-with-iam.html" target="_blank" rel="noopener noreferrer">AWS permissions documentation</a></details></section>`;
}
function bindRekognition() {
  const form = $('#rekognition-form');
  if (!form) return;
  form.onsubmit = async (e) => {
    e.preventDefault();
    const button = form.querySelector('[type=submit]');
    button.disabled = true;
    try {
      await api('settings/rekognition', {
        method: 'PUT',
        body: JSON.stringify(Object.fromEntries(new FormData(form))),
      });
      form.reset();
      await render();
      toast('Rekognition credentials registered. Delivery detection can now be enabled.');
    } catch (err) {
      $('#aws-result').textContent = err.message;
    } finally {
      button.disabled = false;
    }
  };
  const remove = $('#remove-rekognition');
  if (remove)
    remove.onclick = async () => {
      remove.disabled = true;
      try {
        await api('settings/rekognition', { method: 'DELETE' });
        await render();
        toast('Credentials removed. Delivery detection disabled for all cameras.');
      } catch (err) {
        $('#aws-result').textContent = err.message;
        remove.disabled = false;
      }
    };
  $('#copy-aws-policy').onclick = async () => {
    const field = $('#aws-policy');
    try {
      await navigator.clipboard.writeText(field.value);
      toast('IAM policy copied.');
    } catch {
      field.focus();
      field.select();
      toast(
        document.execCommand('copy')
          ? 'IAM policy copied.'
          : 'Policy selected. Use Copy to copy it.',
      );
    }
  };
}
