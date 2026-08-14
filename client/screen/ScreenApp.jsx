import { useEffect, useRef, useState } from 'react';
import { getWinnerLayout, isRegistrationView, maskGeneratedPhone } from '../../public/screen-utils.js';
import Grainient from './Grainient.jsx';

const grainientProps = {
  color1: '#64aeff', color2: '#000000', color3: '#4a6fa0', timeSpeed: 1.6,
  colorBalance: 0, warpStrength: 1, warpFrequency: 5, warpSpeed: 1.7,
  warpAmplitude: 39, blendAngle: -2, blendSoftness: 0.05, rotationAmount: 500,
  noiseScale: 2, grainAmount: 0.1, grainScale: 2, grainAnimated: false,
  contrast: 1.5, gamma: 1, saturation: 1, centerX: 0, centerY: 0, zoom: 0.9
};

function useLotteryState() {
  const [state, setState] = useState({ participantCount: 0, draw: { status: 'idle', winners: [] } });
  useEffect(() => {
    let active = true;
    fetch('/api/public-state').then((response) => response.json()).then((value) => { if (active) setState(value); });
    const events = new EventSource('/api/events');
    events.addEventListener('state', (event) => { if (active) setState(JSON.parse(event.data)); });
    return () => { active = false; events.close(); };
  }, []);
  return state;
}

function Confetti({ roundId }) {
  const canvasRef = useRef(null);
  useEffect(() => {
    if (!roundId || matchMedia('(prefers-reduced-motion: reduce)').matches) return undefined;
    const canvas = canvasRef.current;
    const context = canvas.getContext('2d');
    const scale = Math.min(devicePixelRatio || 1, 2);
    canvas.width = innerWidth * scale;
    canvas.height = innerHeight * scale;
    context.scale(scale, scale);
    const colors = ['#67e8f9', '#268dff', '#f0f9ff', '#66f0c4'];
    const count = innerWidth < 700 ? 90 : 150;
    const pieces = Array.from({ length: count }, () => ({ x: Math.random() * innerWidth, y: -20 - Math.random() * innerHeight * 0.4, vx: (Math.random() - 0.5) * 4, vy: 3 + Math.random() * 6, r: 3 + Math.random() * 5, color: colors[Math.floor(Math.random() * colors.length)], angle: Math.random() * Math.PI }));
    const start = performance.now();
    let frame;
    const draw = (now) => {
      context.clearRect(0, 0, innerWidth, innerHeight);
      for (const piece of pieces) {
        piece.x += piece.vx; piece.y += piece.vy; piece.angle += 0.08;
        context.save(); context.translate(piece.x, piece.y); context.rotate(piece.angle);
        context.fillStyle = piece.color; context.fillRect(-piece.r, -piece.r / 2, piece.r * 2, piece.r); context.restore();
      }
      if (now - start < 4200) frame = requestAnimationFrame(draw);
      else context.clearRect(0, 0, innerWidth, innerHeight);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [roundId]);
  return <canvas ref={canvasRef} id="confetti" aria-hidden="true" />;
}

function RollingStage({ prizeName }) {
  const [phone, setPhone] = useState(maskGeneratedPhone());
  useEffect(() => { const timer = setInterval(() => setPhone(maskGeneratedPhone()), 72); return () => clearInterval(timer); }, []);
  return <section className="rolling-stage"><p className="eyebrow">Drawing / Live</p><h1>{prizeName}</h1><div className="rolling-phone">{phone}</div><p>幸运号码正在抵达现场</p></section>;
}

function useCompactViewport() {
  const [compact, setCompact] = useState(() => matchMedia('(max-width: 700px)').matches);
  useEffect(() => {
    const media = matchMedia('(max-width: 700px)');
    const update = () => setCompact(media.matches);
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);
  return compact;
}

function WinnerStage({ draw }) {
  const compactViewport = useCompactViewport();
  const layout = getWinnerLayout(draw.winners.length, compactViewport);
  const [page, setPage] = useState(0);
  useEffect(() => setPage(0), [draw.roundId, layout.pageCount]);
  useEffect(() => {
    if (layout.pageCount <= 1 || matchMedia('(prefers-reduced-motion: reduce)').matches) return undefined;
    const timer = setInterval(() => setPage((current) => (current + 1) % layout.pageCount), 5000);
    return () => clearInterval(timer);
  }, [layout.pageCount]);
  const start = page * layout.pageSize;
  const winners = draw.winners.slice(start, start + layout.pageSize);

  return <section id="winner-stage" className={`winner-stage winner-stage--${layout.density}`} data-winner-count={draw.winners.length}>
    <div className="winner-heading"><p className="eyebrow">Selected / Congratulations</p><h1>{draw.prizeName}</h1></div>
    <div id="screen-winners" className="winner-grid">{winners.map((item, index) => <div className="winner-card" style={{ animationDelay: `${index * 55}ms` }} key={`${draw.roundId}-${item.participantId ?? start + index}`}>{item.phoneMasked}</div>)}</div>
    {layout.pageCount > 1 && <p className="winner-page" aria-live="polite"><strong>{page + 1}</strong> / {layout.pageCount}<span>{draw.winners.length} 位中奖者</span></p>}
  </section>;
}

export default function ScreenApp() {
  const state = useLotteryState();
  const [qrUrl, setQrUrl] = useState('');
  const registration = isRegistrationView(location.search);
  useEffect(() => { fetch(`/api/qr?origin=${encodeURIComponent(location.origin)}`).then((response) => response.json()).then((data) => setQrUrl(data.dataUrl)); }, []);
  const revealed = !registration && state.draw.status === 'revealed' && state.draw.winners.length > 0;
  const rolling = !registration && state.draw.status === 'rolling';

  return <>
    <Grainient className="grainient-background" {...grainientProps} />
    <Confetti roundId={revealed ? state.draw.roundId : null} />
    <header className="screen-header"><div className="brand"><div className="brand-mark"><span>01</span></div><div><strong>每日抽奖</strong><span>DAILY LUCKY DRAW</span></div></div><div className="screen-count"><span>已参与</span><strong id="screen-count">{state.participantCount}</strong><small>人</small></div></header>
    <main className="stage">
      {!rolling && !revealed && <section id="idle-stage" className="idle-stage"><div className="headline"><p className="eyebrow">Daily Draw / Live</p><h1>此刻入场<br />下一位幸运是你</h1><p>扫描二维码，输入手机号即可参与现场抽奖</p></div><div className="qr-block"><img id="screen-qr" src={qrUrl} alt="现场报名二维码" /><span>扫码参与抽奖</span></div></section>}
      {rolling && <RollingStage prizeName={state.draw.prizeName} />}
      {revealed && <WinnerStage draw={state.draw} />}
    </main>
    <footer className="screen-footer"><span>LIVE</span><div></div><p>LUCK IS HAPPENING / 2026</p></footer>
  </>;
}
