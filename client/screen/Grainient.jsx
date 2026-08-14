import { useEffect, useRef, useState } from 'react';
import { Mesh, Program, Renderer, Triangle } from 'ogl';

const hexToRgb = (hex) => {
  const result = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(hex);
  if (!result) return [1, 1, 1];
  return result.slice(1).map((value) => parseInt(value, 16) / 255);
};

const vertex = `#version 300 es
in vec2 position;
void main() { gl_Position = vec4(position, 0.0, 1.0); }
`;

const fragment = `#version 300 es
precision highp float;
uniform vec2 iResolution;
uniform float iTime;
uniform float uTimeSpeed;
uniform float uColorBalance;
uniform float uWarpStrength;
uniform float uWarpFrequency;
uniform float uWarpSpeed;
uniform float uWarpAmplitude;
uniform float uBlendAngle;
uniform float uBlendSoftness;
uniform float uRotationAmount;
uniform float uNoiseScale;
uniform float uGrainAmount;
uniform float uGrainScale;
uniform float uGrainAnimated;
uniform float uContrast;
uniform float uGamma;
uniform float uSaturation;
uniform vec2 uCenterOffset;
uniform float uZoom;
uniform vec3 uColor1;
uniform vec3 uColor2;
uniform vec3 uColor3;
out vec4 fragColor;
#define S(a,b,t) smoothstep(a,b,t)
mat2 Rot(float a){float s=sin(a),c=cos(a);return mat2(c,-s,s,c);}
vec2 hash(vec2 p){p=vec2(dot(p,vec2(2127.1,81.17)),dot(p,vec2(1269.5,283.37)));return fract(sin(p)*43758.5453);}
float noise(vec2 p){vec2 i=floor(p),f=fract(p),u=f*f*(3.0-2.0*f);float n=mix(mix(dot(-1.0+2.0*hash(i),f),dot(-1.0+2.0*hash(i+vec2(1.0,0.0)),f-vec2(1.0,0.0)),u.x),mix(dot(-1.0+2.0*hash(i+vec2(0.0,1.0)),f-vec2(0.0,1.0)),dot(-1.0+2.0*hash(i+vec2(1.0)),f-vec2(1.0)),u.x),u.y);return 0.5+0.5*n;}
void main(){
  float t=iTime*uTimeSpeed;
  vec2 uv=gl_FragCoord.xy/iResolution.xy;
  float ratio=iResolution.x/iResolution.y;
  vec2 tuv=(uv-0.5+uCenterOffset)/max(uZoom,0.001);
  float degree=noise(vec2(t*0.1,tuv.x*tuv.y)*uNoiseScale);
  tuv.y/=ratio;
  tuv*=Rot(radians((degree-0.5)*uRotationAmount+180.0));
  tuv.y*=ratio;
  float amplitude=uWarpAmplitude/max(uWarpStrength,0.001);
  float warpTime=t*uWarpSpeed;
  tuv.x+=sin(tuv.y*uWarpFrequency+warpTime)/amplitude;
  tuv.y+=sin(tuv.x*(uWarpFrequency*1.5)+warpTime)/(amplitude*0.5);
  float s=max(uBlendSoftness,0.0), b=uColorBalance;
  float blendX=(tuv*Rot(radians(uBlendAngle))).x;
  float edge0=-0.3-b-s, edge1=0.2-b+s;
  vec3 layer1=mix(uColor3,uColor2,S(edge0,edge1,blendX));
  vec3 layer2=mix(uColor2,uColor1,S(edge0,edge1,blendX));
  vec3 col=mix(layer1,layer2,S(0.5-b+s,-0.3-b-s,tuv.y));
  vec2 grainUv=uv*max(uGrainScale,0.001);
  if(uGrainAnimated>0.5) grainUv+=vec2(iTime*0.05);
  float grain=fract(sin(dot(grainUv,vec2(12.9898,78.233)))*43758.5453);
  col+=(grain-0.5)*uGrainAmount;
  col=(col-0.5)*uContrast+0.5;
  float luma=dot(col,vec3(0.2126,0.7152,0.0722));
  col=mix(vec3(luma),col,uSaturation);
  col=pow(max(col,0.0),vec3(1.0/max(uGamma,0.001)));
  fragColor=vec4(clamp(col,0.0,1.0),1.0);
}
`;

export default function Grainient({ className = '', ...props }) {
  const containerRef = useRef(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return undefined;

    let renderer;
    try {
      const probe = document.createElement('canvas');
      const webgl2 = probe.getContext('webgl2');
      if (!webgl2) {
        setFailed(true);
        return undefined;
      }
      webgl2.getExtension('WEBGL_lose_context')?.loseContext();
      const mobile = matchMedia('(max-width: 700px)').matches;
      renderer = new Renderer({ webgl: 2, alpha: false, antialias: false, dpr: Math.min(devicePixelRatio || 1, mobile ? 1 : 2) });
    } catch {
      setFailed(true);
      return undefined;
    }

    const { gl } = renderer;
    const canvas = gl.canvas;
    canvas.setAttribute('aria-hidden', 'true');
    container.appendChild(canvas);
    const program = new Program(gl, {
      vertex,
      fragment,
      uniforms: {
        iTime: { value: 0 }, iResolution: { value: new Float32Array([1, 1]) },
        uTimeSpeed: { value: props.timeSpeed }, uColorBalance: { value: props.colorBalance },
        uWarpStrength: { value: props.warpStrength }, uWarpFrequency: { value: props.warpFrequency },
        uWarpSpeed: { value: props.warpSpeed }, uWarpAmplitude: { value: props.warpAmplitude },
        uBlendAngle: { value: props.blendAngle }, uBlendSoftness: { value: props.blendSoftness },
        uRotationAmount: { value: props.rotationAmount }, uNoiseScale: { value: props.noiseScale },
        uGrainAmount: { value: props.grainAmount }, uGrainScale: { value: props.grainScale },
        uGrainAnimated: { value: props.grainAnimated ? 1 : 0 }, uContrast: { value: props.contrast },
        uGamma: { value: props.gamma }, uSaturation: { value: props.saturation },
        uCenterOffset: { value: new Float32Array([props.centerX, props.centerY]) }, uZoom: { value: props.zoom },
        uColor1: { value: new Float32Array(hexToRgb(props.color1)) },
        uColor2: { value: new Float32Array(hexToRgb(props.color2)) },
        uColor3: { value: new Float32Array(hexToRgb(props.color3)) }
      }
    });
    const mesh = new Mesh(gl, { geometry: new Triangle(gl), program });
    const render = () => renderer.render({ scene: mesh });
    const setSize = () => {
      const rect = container.getBoundingClientRect();
      const width = Math.max(1, Math.floor(rect.width));
      const height = Math.max(1, Math.floor(rect.height));
      const bufferPixels = width * height * renderer.dpr * renderer.dpr;
      const renderScale = Math.min(1, Math.sqrt(900_000 / bufferPixels));
      renderer.setSize(Math.max(1, Math.floor(width * renderScale)), Math.max(1, Math.floor(height * renderScale)));
      canvas.style.width = '100%';
      canvas.style.height = '100%';
      program.uniforms.iResolution.value.set([gl.drawingBufferWidth, gl.drawingBufferHeight]);
      render();
    };
    const resizeObserver = new ResizeObserver(setSize);
    resizeObserver.observe(container);
    setSize();

    let frame = 0;
    let inViewport = true;
    const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
    const startedAt = performance.now();
    const loop = (time) => {
      program.uniforms.iTime.value = (time - startedAt) * 0.001;
      render();
      frame = requestAnimationFrame(loop);
    };
    const sync = () => {
      if (!reducedMotion && inViewport && !document.hidden && frame === 0) frame = requestAnimationFrame(loop);
      if ((reducedMotion || !inViewport || document.hidden) && frame !== 0) { cancelAnimationFrame(frame); frame = 0; }
    };
    const intersectionObserver = new IntersectionObserver(([entry]) => { inViewport = entry.isIntersecting; sync(); });
    intersectionObserver.observe(container);
    document.addEventListener('visibilitychange', sync);
    sync();

    return () => {
      if (frame) cancelAnimationFrame(frame);
      resizeObserver.disconnect();
      intersectionObserver.disconnect();
      document.removeEventListener('visibilitychange', sync);
      canvas.remove();
      gl.getExtension('WEBGL_lose_context')?.loseContext();
    };
  }, []);

  return <div ref={containerRef} className={`grainient-container ${failed ? 'grainient-fallback' : ''} ${className}`.trim()} data-webgl={failed ? 'failed' : 'ready'} />;
}
