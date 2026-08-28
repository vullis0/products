import { useCallback, useEffect, useId, useMemo, useRef } from 'react'
import { gsap } from 'gsap'
import './MaskedHeading.css'

const clamp = (value, min, max) => Math.min(max, Math.max(min, value))

const MaskedHeading = ({
  text = 'Designed in the details',
  tag = 'h2',
  fillScale = 1.25,
  parallax = 26,
  drift = 18,
  brightness = 1,
  saturation = 1,
  grayscale = false,
  reveal = 'rise',
  duration = 1.1,
  stagger = 0.09,
  trigger = 'view',
  align = 'left',
  weight = 500,
  tracking = -0.075,
  lineHeight = 0.88,
  textScale = 0.1,
  className = '',
  style,
  ...rest
}) => {
  const rootRef = useRef(null)
  const measureRef = useRef(null)
  const revealRef = useRef(null)
  const fillRef = useRef(null)
  const wordRefs = useRef([])
  const baselineRefs = useRef([])
  const glyphRefs = useRef([])
  const tweenRef = useRef(null)
  const offsetRef = useRef({ x: 0, y: 0, tx: 0, ty: 0 })
  const clipId = `mh-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`
  const words = useMemo(() => String(text).split(/\s+/).filter(Boolean), [text])
  const settingsRef = useRef({})
  settingsRef.current = { fillScale, parallax, drift, brightness, saturation, grayscale, textScale }

  const place = useCallback(() => {
    const root = rootRef.current
    const fill = fillRef.current
    if (!root || !fill) return
    const settings = settingsRef.current
    const maxX = Math.max(0, ((settings.fillScale - 1) / 2) * root.clientWidth)
    const maxY = Math.max(0, ((settings.fillScale - 1) / 2) * root.clientHeight)
    const offset = offsetRef.current
    fill.style.transform = `translate3d(${clamp(offset.x, -maxX, maxX).toFixed(2)}px, ${clamp(offset.y, -maxY, maxY).toFixed(2)}px, 0) scale(${settings.fillScale})`
    fill.style.filter = `brightness(${settings.brightness}) saturate(${settings.saturation})${settings.grayscale ? ' grayscale(1)' : ''}`
  }, [])

  const sync = useCallback(() => {
    const root = rootRef.current
    const measure = measureRef.current
    if (!root || !measure) return
    const settings = settingsRef.current
    root.style.fontSize = `${clamp(root.clientWidth * settings.textScale, 20, 200).toFixed(1)}px`
    const computed = window.getComputedStyle(measure)
    wordRefs.current.forEach((word, index) => {
      const baseline = baselineRefs.current[index]
      const glyph = glyphRefs.current[index]
      if (!word || !baseline || !glyph) return
      glyph.setAttribute('x', `${word.offsetLeft}`)
      glyph.setAttribute('y', `${baseline.offsetTop}`)
      glyph.style.fontFamily = computed.fontFamily
      glyph.style.fontSize = computed.fontSize
      glyph.style.fontWeight = computed.fontWeight
      glyph.style.fontStyle = computed.fontStyle
      glyph.style.letterSpacing = computed.letterSpacing
    })
    place()
  }, [place])

  useEffect(() => {
    const root = rootRef.current
    if (!root) return undefined
    sync()
    const resizeObserver = new ResizeObserver(sync)
    resizeObserver.observe(root)
    document.fonts?.ready?.then(sync).catch(() => {})

    let raf = 0
    let last = performance.now()
    let clock = 0
    let visible = true
    let pageVisible = !document.hidden
    const motionPreference = window.matchMedia('(prefers-reduced-motion: reduce)')
    let reducedMotion = motionPreference.matches
    const stop = () => { if (raf) cancelAnimationFrame(raf); raf = 0 }
    const frame = (now) => {
      const dt = Math.min(0.05, (now - last) / 1000)
      last = now
      clock += dt
      const offset = offsetRef.current
      const settings = settingsRef.current
      const ease = 1 - Math.exp(-dt / 0.18)
      offset.x += (offset.tx + Math.sin(clock * 0.21) * settings.drift - offset.x) * ease
      offset.y += (offset.ty + Math.cos(clock * 0.17) * settings.drift * 0.6 - offset.y) * ease
      place()
      raf = requestAnimationFrame(frame)
    }
    const maybeStart = () => {
      if (!visible || !pageVisible || reducedMotion || raf) return
      last = performance.now()
      raf = requestAnimationFrame(frame)
    }
    const onMove = (event) => {
      const settings = settingsRef.current
      if (settings.parallax <= 0) return
      const rect = root.getBoundingClientRect()
      offsetRef.current.tx = clamp(((event.clientX - rect.left) / (rect.width || 1)) * 2 - 1, -1, 1) * -settings.parallax
      offsetRef.current.ty = clamp(((event.clientY - rect.top) / (rect.height || 1)) * 2 - 1, -1, 1) * -settings.parallax
    }
    const onLeave = () => { offsetRef.current.tx = 0; offsetRef.current.ty = 0 }
    const intersectionObserver = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting
      visible ? maybeStart() : stop()
    })
    const onVisibility = () => {
      pageVisible = !document.hidden
      pageVisible ? maybeStart() : stop()
    }
    const onMotionPreference = (event) => {
      reducedMotion = event.matches
      if (reducedMotion) {
        stop()
        offsetRef.current = { x: 0, y: 0, tx: 0, ty: 0 }
        place()
      } else {
        maybeStart()
      }
    }
    root.addEventListener('pointermove', onMove)
    root.addEventListener('pointerleave', onLeave)
    intersectionObserver.observe(root)
    document.addEventListener('visibilitychange', onVisibility)
    motionPreference.addEventListener('change', onMotionPreference)
    maybeStart()
    return () => {
      stop()
      resizeObserver.disconnect()
      intersectionObserver.disconnect()
      document.removeEventListener('visibilitychange', onVisibility)
      motionPreference.removeEventListener('change', onMotionPreference)
      root.removeEventListener('pointermove', onMove)
      root.removeEventListener('pointerleave', onLeave)
    }
  }, [place, sync])

  useEffect(() => { sync() }, [sync, words, tag, align, weight, tracking, lineHeight, textScale])

  useEffect(() => {
    const root = rootRef.current
    const layer = revealRef.current
    if (!root || !layer) return undefined
    const glyphs = glyphRefs.current.filter(Boolean)
    if (!glyphs.length) return undefined
    const riseDistance = () => (parseFloat(window.getComputedStyle(root).fontSize) || 48) * 1.15
    const settle = () => { gsap.set(glyphs, { y: 0 }); gsap.set(layer, { opacity: 1, scale: 1, clipPath: 'inset(0% 0% 0% 0%)' }) }
    const rest = () => {
      if (reveal === 'rise') gsap.set(glyphs, { y: riseDistance() })
      if (reveal === 'wipe') gsap.set(layer, { clipPath: 'inset(0% 100% 0% 0%)' })
      if (reveal === 'fade') gsap.set(layer, { opacity: 0, scale: 1.08 })
    }
    if (reveal === 'none' || window.matchMedia('(prefers-reduced-motion: reduce)').matches) { settle(); return undefined }
    const play = () => {
      tweenRef.current?.kill()
      if (reveal === 'rise') {
        gsap.set(layer, { opacity: 1, scale: 1, clipPath: 'inset(0% 0% 0% 0%)' })
        tweenRef.current = gsap.fromTo(glyphs, { y: riseDistance() }, { y: 0, duration, stagger, ease: 'power4.out', overwrite: 'auto' })
      } else if (reveal === 'wipe') {
        gsap.set(glyphs, { y: 0 })
        const state = { progress: 100 }
        tweenRef.current = gsap.to(state, { progress: 0, duration, ease: 'power3.inOut', overwrite: 'auto', onUpdate: () => { layer.style.clipPath = `inset(0% ${state.progress}% 0% 0%)` } })
      } else {
        gsap.set(glyphs, { y: 0 })
        tweenRef.current = gsap.fromTo(layer, { opacity: 0, scale: 1.08 }, { opacity: 1, scale: 1, duration, ease: 'power3.out', overwrite: 'auto' })
      }
    }
    if (trigger === 'hover') {
      settle()
      root.addEventListener('pointerenter', play)
      return () => { root.removeEventListener('pointerenter', play); tweenRef.current?.kill() }
    }
    if (trigger === 'view') {
      settle()
      rest()
      const observer = new IntersectionObserver((entries) => {
        if (entries.some((entry) => entry.isIntersecting)) { play(); observer.disconnect() }
      }, { threshold: 0.25 })
      observer.observe(root)
      return () => { observer.disconnect(); tweenRef.current?.kill() }
    }
    play()
    return () => tweenRef.current?.kill()
  }, [reveal, trigger, duration, stagger, words])

  const Tag = tag
  return (
    <Tag ref={rootRef} className={`masked-heading ${className}`.trim()} style={{ textAlign: align, fontWeight: weight, letterSpacing: `${tracking}em`, lineHeight, ...style }} aria-label={text} {...rest}>
      <span ref={measureRef} className="masked-heading__measure" aria-hidden="true">
        {words.map((word, index) => (
          <span key={`${word}-${index}`} ref={(element) => { wordRefs.current[index] = element }} className="masked-heading__word">
            {word}<i ref={(element) => { baselineRefs.current[index] = element }} className="masked-heading__baseline" />
          </span>
        ))}
      </span>
      <svg className="masked-heading__defs" aria-hidden="true" focusable="false">
        <defs><clipPath id={clipId} clipPathUnits="userSpaceOnUse">
          {words.map((word, index) => <text key={`${word}-${index}`} ref={(element) => { glyphRefs.current[index] = element }}>{word}</text>)}
        </clipPath></defs>
      </svg>
      <span ref={revealRef} className="masked-heading__reveal" aria-hidden="true">
        <span ref={fillRef} className="masked-heading__fill" style={{ clipPath: `url(#${clipId})` }} />
      </span>
      <span className="masked-heading__fallback" aria-hidden="true">{text}</span>
    </Tag>
  )
}

export default MaskedHeading
