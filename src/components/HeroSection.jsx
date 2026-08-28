import { lazy, Suspense } from 'react'
import { ArrowDown } from 'lucide-react'
import { portfolioContent as content } from '../data/content.js'
import MaskedHeading from './MaskedHeading.jsx'

const Grainient = lazy(() => import('./Grainient.jsx'))

export function HeroSection() {
  const { hero } = content

  return (
    <section className="hero" id="top">
      <div className="hero__grainient" data-motion-hero-bg aria-hidden="true">
        <Suspense fallback={null}>
          <Grainient
            color1="#64aeff"
            color2="#000000"
            color3="#4a6fa0"
            timeSpeed={2.95}
            colorBalance={0.0}
            warpStrength={1.0}
            warpFrequency={5.0}
            warpSpeed={2.0}
            warpAmplitude={50.0}
            blendAngle={0.0}
            blendSoftness={0.05}
            rotationAmount={500.0}
            noiseScale={2.0}
            grainAmount={0.1}
            grainScale={2.0}
            grainAnimated={false}
            contrast={1.5}
            gamma={1.0}
            saturation={1.0}
            centerX={0.0}
            centerY={0.0}
            zoom={0.9}
          />
        </Suspense>
      </div>
      <div className="hero__veil" />
      <div className="hero__grain" />
      <div className="hero__terrain" aria-hidden="true" />

      <div className="site-shell hero__shell">
        <div className="hero__body">
          <div className="hero__eyebrow" data-motion-hero-meta><span className="live-dot" />{hero.eyebrow}<span className="hero__grid-label">{hero.gridLabel}</span></div>
          <div className="motion-clip hero__title-clip">
            <MaskedHeading
              className="hero__masked-heading"
              data-motion-hero-title
              text={hero.title}
              tag="h1"
              fillScale={1.16}
              parallax={18}
              drift={8}
              brightness={1.35}
              saturation={1.45}
              reveal="none"
              align="center"
              weight={500}
              tracking={-0.085}
              lineHeight={1.06}
              textScale={0.09}
            />
          </div>
          <p className="hero__description" data-motion-hero-meta>{hero.description}</p>
        </div>

        <div className="hero__footer" data-motion-hero-meta>
          <a className="scroll-cue" href="#about"><span className="scroll-cue__icon"><ArrowDown size={15} /></span><span>{hero.directionHint}</span></a>
          <div className="hero__meta"><span>{hero.location}</span><span>{hero.status}</span><span>© 2026</span></div>
        </div>
        </div>
    </section>
  )
}
