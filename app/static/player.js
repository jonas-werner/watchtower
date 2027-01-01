import { VideoRTC } from './vendor/video-rtc.js';

class CameraPlayer extends VideoRTC {
  constructor() {
    super();
    this.mode = 'webrtc,mse';
    this.pcConfig.iceServers = [];
    this.DISCONNECT_TIMEOUT = 0;
    this.visibilityThreshold = 0.1;
  }
  oninit() {
    const hd = this.dataset.quality === 'main';
    this.media = hd ? 'video,audio' : 'video';
    super.oninit();
    this.video.muted = !hd;
    this.video.controls = true;
    this.video.addEventListener('playing', () => this.status(true));
    this.video.addEventListener('waiting', () => this.status(false));
    this.video.addEventListener('error', () => this.status(false));
  }
  play() {
    // A stream change can abort a pending play request without blocking audio.
    this.video.play().catch((error) => {
      if (error.name === 'AbortError') return;
      if (error.name === 'NotAllowedError' && !this.video.muted) {
        this.video.muted = true;
        return super.play();
      }
      console.warn(error);
    });
  }
  status(playing) {
    const label = this.parentElement?.querySelector('.live-tag');
    if (label) {
      label.classList.toggle('playing', playing);
      label.innerHTML = `<span class="dot"></span>${playing ? 'LIVE' : 'CONNECTING'}`;
    }
  }
  onclose() {
    this.status(false);
    return super.onclose();
  }
}
customElements.define('camera-player', CameraPlayer);
export function startPlayers() {
  document.querySelectorAll('camera-player[data-cam]').forEach((e) => {
    e.style.display = 'block';
    e.style.height = '100%';
    e.src = `/api/live/${e.dataset.cam}?quality=${e.dataset.quality || 'sub'}`;
  });
}
