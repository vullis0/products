import { useEffect, useRef } from 'react'
import { Renderer, Program, Mesh, Triangle } from 'ogl'
import './Grainient.css'

const hexToRgb = (hex) => {
  const result = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(hex)
  if (!result) return [1, 1, 1]
  return [parseInt(result[1], 16) / 255, parseInt(result[2], 16) / 255, parseInt(result[3], 16) / 255]
}

const vertex = `#version 300 es
in vec2 position;
void main() { gl_Position = vec4(position, 0.0, 1.0); }`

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
float noise(vec2 p){vec2 i=floor(p),f=fract(p),u=f*f*(3.0-2.0*f);float n=mix(mix(dot(-1.0+2.0*hash(i),f),dot(-1.0+2.0*hash(i+vec2(1.0,0.0)),f-vec2(1.0,0.0)),u.x),mix(dot(-1.0+2.0*hash(i+vec2(0.0,1.0)),f-vec2(0.0,1.0)),dot(-1.0+2.0*hash(i+vec2(1.0,1.0)),f-vec2(1.0,1.0)),u.x),u.y);return 0.5+0.5*n;}
void main(){
  float t=iTime*uTimeSpeed;
  vec2 uv=gl_FragCoord.xy/iResolution.xy;
  float ratio=iResolution.x/iResolution.y;
  vec2 tuv=(uv-0.5+uCenterOffset)/max(uZoom,0.001);
  float degree=noise(vec2(t*0.1,tuv.x*tuv.y)*uNoiseScale);
  tuv.y*=1.0/ratio;
  tuv*=Rot(radians((degree-0.5)*uRotationAmount+180.0));
  tuv.y*=ratio;
  float amplitude=uWarpAmplitude/max(uWarpStrength,0.001);
  float warpTime=t*uWarpSpeed;
  tuv.x+=sin(tuv.y*uWarpFrequency+warpTime)/amplitude;
  tuv.y+=sin(tuv.x*(uWarpFrequency*1.5)+warpTime)/(amplitude*0.5);
  float b=uColorBalance;
  float s=max(uBlendSoftness,0.0);
  float blendX=(tuv*Rot(radians(uBlendAngle))).x;
  float edge0=-0.3-b-s;
  float edge1=0.2-b+s;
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
}`

const Grainient = ({
  timeSpeed = 0.25,
  colorBalance = 0,
  warpStrength = 1,
  warpFrequency = 5,
  warpSpeed = 2,
  warpAmplitude = 50,
  blendAngle = 0,
  blendSoftness = 0.05,
  rotationAmount = 500,
  noiseScale = 2,
  grainAmount = 0.1,
  grainScale = 2,
  grainAnimated = false,
  contrast = 1.5,
  gamma = 1,
  saturation = 1,
  centerX = 0,
  centerY = 0,
  zoom = 0.9,
  color1 = '#55D8FF',
  color2 = '#08254D',
  color3 = '#020712',
  className = '',
}) => {
  const containerRef = useRef(null)
  const contextRef = useRef(null)

  useEffect(() => {
    const container = containerRef.current
    if (!container) return undefined

    let context
    try {
      const compactViewport = window.matchMedia('(max-width: 900px)').matches
      const maxDpr = compactViewport ? 1.35 : 1.25
      const targetFps = compactViewport ? 30 : 45
      const motionPreference = window.matchMedia('(prefers-reduced-motion: reduce)')
      const renderer = new Renderer({ webgl: 2, alpha: true, antialias: false, dpr: Math.min(window.devicePixelRatio || 1, maxDpr) })
      const gl = renderer.gl
      const canvas = gl.canvas
      const loseContext = gl.getExtension('WEBGL_lose_context')
      canvas.setAttribute('aria-hidden', 'true')
      canvas.className = 'grainient-canvas'
      container.appendChild(canvas)

      const program = new Program(gl, {
        vertex,
        fragment,
        uniforms: {
          iTime: { value: 0 }, iResolution: { value: new Float32Array([1, 1]) },
          uTimeSpeed: { value: timeSpeed }, uColorBalance: { value: colorBalance },
          uWarpStrength: { value: warpStrength }, uWarpFrequency: { value: warpFrequency },
          uWarpSpeed: { value: warpSpeed }, uWarpAmplitude: { value: warpAmplitude },
          uBlendAngle: { value: blendAngle }, uBlendSoftness: { value: blendSoftness },
          uRotationAmount: { value: rotationAmount }, uNoiseScale: { value: noiseScale },
          uGrainAmount: { value: grainAmount }, uGrainScale: { value: grainScale },
          uGrainAnimated: { value: grainAnimated ? 1 : 0 }, uContrast: { value: contrast },
          uGamma: { value: gamma }, uSaturation: { value: saturation },
          uCenterOffset: { value: new Float32Array([centerX, centerY]) }, uZoom: { value: zoom },
          uColor1: { value: new Float32Array(hexToRgb(color1)) },
          uColor2: { value: new Float32Array(hexToRgb(color2)) },
          uColor3: { value: new Float32Array(hexToRgb(color3)) },
        },
      })
      const mesh = new Mesh(gl, { geometry: new Triangle(gl), program })
      context = { renderer, gl, canvas, program, mesh }
      contextRef.current = context

      const setSize = () => {
        const rect = container.getBoundingClientRect()
        renderer.setSize(Math.max(1, Math.floor(rect.width)), Math.max(1, Math.floor(rect.height)))
        const resolution = program.uniforms.iResolution.value
        resolution[0] = gl.drawingBufferWidth
        resolution[1] = gl.drawingBufferHeight
        renderer.render({ scene: mesh })
      }
      const resizeObserver = new ResizeObserver(setSize)
      resizeObserver.observe(container)
      setSize()

      let raf = 0
      let visible = true
      let pageVisible = !document.hidden
      let reducedMotion = motionPreference.matches
      let lastRender = 0
      const start = performance.now()
      const frameInterval = 1000 / targetFps
      const stop = () => { if (raf) cancelAnimationFrame(raf); raf = 0 }
      const play = (time) => {
        if (time - lastRender >= frameInterval) {
          lastRender = time
          program.uniforms.iTime.value = (time - start) * 0.001
          renderer.render({ scene: mesh })
        }
        raf = requestAnimationFrame(play)
      }
      const maybeStart = () => { if (visible && pageVisible && !reducedMotion && !raf) raf = requestAnimationFrame(play) }
      const intersectionObserver = new IntersectionObserver(([entry]) => {
        visible = entry.isIntersecting
        visible ? maybeStart() : stop()
      })
      intersectionObserver.observe(container)
      const onVisibility = () => { pageVisible = !document.hidden; pageVisible ? maybeStart() : stop() }
      const onMotionPreference = (event) => {
        reducedMotion = event.matches
        if (reducedMotion) {
          stop()
          program.uniforms.iTime.value = 0
          renderer.render({ scene: mesh })
        } else {
          maybeStart()
        }
      }
      document.addEventListener('visibilitychange', onVisibility)
      motionPreference.addEventListener('change', onMotionPreference)
      maybeStart()

      return () => {
        stop()
        resizeObserver.disconnect()
        intersectionObserver.disconnect()
        document.removeEventListener('visibilitychange', onVisibility)
        motionPreference.removeEventListener('change', onMotionPreference)
        contextRef.current = null
        try { container.removeChild(canvas) } catch { /* canvas may already be detached */ }
        loseContext?.loseContext()
      }
    } catch {
      container.dataset.fallback = 'true'
      return () => { delete container.dataset.fallback }
    }
  }, [])

  useEffect(() => {
    const context = contextRef.current
    if (!context) return
    const u = context.program.uniforms
    u.uTimeSpeed.value = timeSpeed
    u.uColorBalance.value = colorBalance
    u.uWarpStrength.value = warpStrength
    u.uWarpFrequency.value = warpFrequency
    u.uWarpSpeed.value = warpSpeed
    u.uWarpAmplitude.value = warpAmplitude
    u.uBlendAngle.value = blendAngle
    u.uBlendSoftness.value = blendSoftness
    u.uRotationAmount.value = rotationAmount
    u.uNoiseScale.value = noiseScale
    u.uGrainAmount.value = grainAmount
    u.uGrainScale.value = grainScale
    u.uGrainAnimated.value = grainAnimated ? 1 : 0
    u.uContrast.value = contrast
    u.uGamma.value = gamma
    u.uSaturation.value = saturation
    u.uCenterOffset.value = new Float32Array([centerX, centerY])
    u.uZoom.value = zoom
    u.uColor1.value = new Float32Array(hexToRgb(color1))
    u.uColor2.value = new Float32Array(hexToRgb(color2))
    u.uColor3.value = new Float32Array(hexToRgb(color3))
  }, [timeSpeed, colorBalance, warpStrength, warpFrequency, warpSpeed, warpAmplitude, blendAngle, blendSoftness, rotationAmount, noiseScale, grainAmount, grainScale, grainAnimated, contrast, gamma, saturation, centerX, centerY, zoom, color1, color2, color3])

  return <div ref={containerRef} className={`grainient-container ${className}`.trim()} aria-hidden="true" />
}

export default Grainient
