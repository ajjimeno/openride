// Street-level photos that follow the ride, shown next to the 3D view.
//
//  * Mapillary  - open, crowd-sourced street imagery. Free client token from
//                 https://www.mapillary.com/dashboard/developers
//  * Google     - Street View through Google's official Maps JavaScript API
//                 (your own API key; Google bills per panorama load beyond
//                 the free monthly quota, so updates are rate-limited).
//
// Coverage varies: on remote roads there may be no imagery for stretches;
// the panel says so and keeps the last photo.
import { t } from './i18n.js';

const R = 6371008.8;
const toRad = (d) => d * Math.PI / 180;
function haversine(a, b) {
  const dLat = toRad(b[0] - a[0]), dLon = toRad(b[1] - a[1]);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(toRad(a[0])) * Math.cos(toRad(b[0])) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
}
const angDiff = (a, b) => Math.abs(((a - b + 540) % 360) - 180);

export class StreetView {
  constructor(el) {
    this.el = el;
    this.provider = 'off';
    this.lastPos = null;
    this.lastAt = 0;
    this.busy = false;
    this.status = el.querySelector('.sv-status');
    this.img = [el.querySelector('img.a'), el.querySelector('img.b')];
    this.front = 0;
    this.gdiv = el.querySelector('.sv-google');
  }

  configure(settings) {
    const p = settings.street_provider || 'off';
    if (p === this.provider && settings.mapillary_token === this.mlyToken && settings.google_maps_key === this.gKey) return;
    this.provider = p;
    this.mlyToken = settings.mapillary_token;
    this.gKey = settings.google_maps_key;
    this.lastPos = null;
    this.el.classList.toggle('google', p === 'google');
    if (p === 'mapillary' && !this.mlyToken) this.say(t('street.need_mapillary'));
    if (p === 'google' && !this.gKey) this.say(t('street.need_google'));
  }

  get enabled() { return this.provider !== 'off'; }

  say(msg) { this.status.textContent = msg; this.status.classList.toggle('hidden', !msg); }

  // called with each state update (lat, lon, heading in degrees)
  update(lat, lon, heading) {
    if (!this.enabled || this.busy || this.el.classList.contains('hidden')) return;
    const now = performance.now();
    const minGap = this.provider === 'google' ? 30 : 20;           // metres between refreshes
    if (this.lastPos && haversine(this.lastPos, [lat, lon]) < minGap) return;
    if (now - this.lastAt < (this.provider === 'google' ? 2500 : 1200)) return;
    this.lastPos = [lat, lon];
    this.lastAt = now;
    this.busy = true;
    const job = this.provider === 'mapillary' ? this.mapillary(lat, lon, heading) : this.google(lat, lon, heading);
    job.catch(e => this.say(String(e.message || e))).finally(() => { this.busy = false; });
  }

  async mapillary(lat, lon, heading) {
    if (!this.mlyToken) return;
    const d = 0.0006;  // ~65 m box
    const url = `https://graph.mapillary.com/images?access_token=${encodeURIComponent(this.mlyToken)}` +
      `&fields=id,thumb_2048_url,computed_compass_angle,compass_angle,computed_geometry,geometry,captured_at,is_pano` +
      `&bbox=${lon - d},${lat - d},${lon + d},${lat + d}&limit=60`;
    const r = await fetch(url);
    if (!r.ok) throw new Error(t(r.status === 401 ? 'street.mapillary_token' : 'street.mapillary_http', { status: r.status }));
    const data = (await r.json()).data || [];
    let best = null, bestScore = Infinity;
    for (const im of data) {
      const g = (im.computed_geometry || im.geometry)?.coordinates;
      if (!g || !im.thumb_2048_url) continue;
      const dist = haversine([lat, lon], [g[1], g[0]]);
      const ang = im.computed_compass_angle ?? im.compass_angle ?? heading;
      const diff = im.is_pano ? 0 : angDiff(ang, heading);
      if (diff > 75) continue;                       // looking the wrong way
      const ageYears = (Date.now() - (im.captured_at || 0)) / 3.15e10;
      const score = dist + diff * 0.6 + Math.min(10, ageYears) * 1.5;
      if (score < bestScore) { bestScore = score; best = im; }
    }
    if (!best) { this.say(t('street.no_mapillary')); return; }
    // Mapillary imagery is CC BY-SA 4.0: credit the source and the licence
    await this.show(best.thumb_2048_url, `© Mapillary, CC BY-SA 4.0 · ${new Date(best.captured_at).getFullYear()}`);
  }

  show(src, credit) {
    return new Promise((resolve) => {
      const back = this.img[1 - this.front];
      back.onload = () => {
        back.classList.add('on'); this.img[this.front].classList.remove('on');
        this.front = 1 - this.front;
        this.say('');
        this.el.querySelector('.sv-credit').textContent = credit;
        resolve();
      };
      back.onerror = () => resolve();
      back.src = src;
    });
  }

  async loadGoogle() {
    if (window.google?.maps?.StreetViewPanorama) return;
    if (!this.gLoading) {
      this.gLoading = new Promise((resolve, reject) => {
        window.__simbiciGmaps = resolve;
        const s = document.createElement('script');
        s.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(this.gKey)}&v=weekly&callback=__simbiciGmaps`;
        s.async = true;
        s.onerror = () => reject(new Error(t('street.google_load')));
        document.head.appendChild(s);
      });
    }
    await this.gLoading;
  }

  async google(lat, lon, heading) {
    if (!this.gKey) return;
    await this.loadGoogle();
    const gm = window.google.maps;
    if (!this.pano) {
      this.pano = new gm.StreetViewPanorama(this.gdiv, {
        disableDefaultUI: true, clickToGo: false, linksControl: false, panControl: false,
        zoomControl: false, motionTracking: false, showRoadLabels: false, addressControl: false,
      });
      this.svc = new gm.StreetViewService();
    }
    const res = await this.svc.getPanorama({ location: { lat, lng: lon }, radius: 60, source: gm.StreetViewSource.OUTDOOR })
      .catch(() => null);
    if (!res || !res.data?.location?.pano) { this.say(t('street.no_google')); return; }
    if (res.data.location.pano !== this.lastPano) {
      this.lastPano = res.data.location.pano;
      this.pano.setPano(this.lastPano);
    }
    this.pano.setPov({ heading, pitch: 0 });
    this.pano.setVisible(true);
    this.say('');
    this.el.querySelector('.sv-credit').textContent = 'Google Street View';
  }
}
