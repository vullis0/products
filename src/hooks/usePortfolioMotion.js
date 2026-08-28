import { useLayoutEffect } from 'react'
import { gsap } from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'

gsap.registerPlugin(ScrollTrigger)

const queryAll = (scope, selector) => Array.from(scope.querySelectorAll(selector))

export function usePortfolioMotion(rootRef) {
  useLayoutEffect(() => {
    const root = rootRef.current
    if (!root) return undefined

    const html = document.documentElement
    const media = gsap.matchMedia()
    const overlay = root.querySelector('[data-motion-opening]')
    let openingGuard = 0

    const finishOpening = () => {
      window.clearTimeout(openingGuard)
      html.classList.add('opening-complete')
      if (overlay) gsap.set(overlay, { autoAlpha: 0, pointerEvents: 'none' })
      ScrollTrigger.refresh()
    }

    const revealEverything = () => {
      const targets = queryAll(root, [
        '[data-motion-nav]',
        '[data-motion-hero-bg]',
        '[data-motion-hero-title]',
        '[data-motion-hero-meta]',
        '[data-motion-label]',
        '[data-motion-heading]',
        '[data-motion-copy]',
        '[data-motion-card]',
        '[data-motion-image]',
        '[data-motion-image] img',
        '[data-motion-contact-wipe]',
      ].join(','))
      gsap.set(targets, { clearProps: 'all' })
      finishOpening()
    }

    const buildOpening = () => {
      const panel = root.querySelector('[data-opening-panel]')
      const labels = queryAll(root, '[data-opening-label]')
      const line = root.querySelector('[data-opening-line]')
      const sweep = root.querySelector('[data-opening-sweep]')
      const navigation = root.querySelector('[data-motion-nav]')
      const heroBackground = root.querySelector('[data-motion-hero-bg]')
      const heroTitle = root.querySelector('[data-motion-hero-title]')
      const heroMeta = queryAll(root, '[data-motion-hero-meta]')

      if (!panel || !heroTitle) {
        finishOpening()
        return
      }

      gsap.set(panel, { yPercent: 0, force3D: true })
      gsap.set(labels, { y: 20, autoAlpha: 0 })
      gsap.set(line, { scaleX: 0, transformOrigin: 'left center' })
      gsap.set(sweep, { scaleX: 0, transformOrigin: 'left center' })
      gsap.set(navigation, { y: -36, autoAlpha: 0, filter: 'blur(12px)' })
      gsap.set(heroBackground, { scale: 1.08, transformOrigin: '50% 50%' })
      gsap.set(heroTitle, { yPercent: 115, scaleX: 0.84, scaleY: 1.08, transformOrigin: '50% 100%' })
      gsap.set(heroMeta, { y: 34, autoAlpha: 0 })

      gsap.timeline({ defaults: { overwrite: 'auto' } })
        .to(labels, { y: 0, autoAlpha: 1, duration: 0.8, stagger: 0.1, ease: 'power3.out' }, 0.08)
        .to(line, { scaleX: 1, duration: 1.35, ease: 'expo.inOut' }, 0.12)
        .to(navigation, { y: 0, autoAlpha: 1, filter: 'blur(0px)', duration: 1.1, ease: 'power4.out' }, 0.34)
        .to(heroBackground, { scale: 1, duration: 2.5, ease: 'power3.out' }, 0.24)
        .to(sweep, { scaleX: 1, duration: 1.05, ease: 'power3.inOut' }, 0.9)
        .to(labels, { y: -16, autoAlpha: 0, duration: 0.5, stagger: 0.05, ease: 'power2.in' }, 0.86)
        .to(panel, { yPercent: 100, duration: 1.28, ease: 'power3.inOut', force3D: true }, 0.92)
        .to([line, sweep], { autoAlpha: 0, duration: 0.38, ease: 'power2.out' }, 1.76)
        .to(heroTitle, { yPercent: 0, scaleX: 1, scaleY: 1, duration: 1.5, ease: 'power4.out' }, 1.05)
        .to(heroMeta, { y: 0, autoAlpha: 1, duration: 1.05, stagger: 0.12, ease: 'power3.out' }, 1.66)
        .call(finishOpening, [], 2.8)

      openingGuard = window.setTimeout(finishOpening, 3800)
    }

    const buildSectionTimelines = () => {
      queryAll(root, '[data-motion-section]').forEach((section) => {
        const label = section.querySelector('[data-motion-label]')
        const heading = section.querySelector('[data-motion-heading]')
        const copy = queryAll(section, '[data-motion-copy]')
        const cards = queryAll(section, '[data-motion-card]')
        const imageFrames = queryAll(section, '[data-motion-image]')
        const imageElements = imageFrames.map((frame) => frame.querySelector('img')).filter(Boolean)
        const contactWipe = section.querySelector('[data-motion-contact-wipe]')
        const timeline = gsap.timeline({
          scrollTrigger: {
            trigger: section,
            start: 'top 78%',
            once: true,
            invalidateOnRefresh: true,
          },
          defaults: { overwrite: 'auto' },
        })

        if (contactWipe) gsap.set(contactWipe, { scaleX: 0 })
        if (label) gsap.set(label, { y: 28, autoAlpha: 0 })
        if (heading) gsap.set(heading, { yPercent: 115, scaleX: 0.92, scaleY: 0.82, autoAlpha: 0 })
        if (copy.length) gsap.set(copy, { y: 42, autoAlpha: 0 })
        if (cards.length) gsap.set(cards, { y: 90, autoAlpha: 0 })
        if (imageFrames.length) gsap.set(imageFrames, { clipPath: 'inset(0% 0% 100% 0%)' })
        if (imageElements.length) gsap.set(imageElements, { '--motion-image-scale': 1.12 })

        if (contactWipe) {
          timeline.to(contactWipe, { scaleX: 1, duration: 1.55, ease: 'power3.inOut' }, 0)
        }
        if (label) {
          timeline.to(label, { y: 0, autoAlpha: 1, duration: 0.9, ease: 'power3.out', clearProps: 'transform,opacity,visibility' }, contactWipe ? 0.38 : 0)
        }
        if (heading) {
          timeline.to(heading, { yPercent: 0, scaleX: 1, scaleY: 1, autoAlpha: 1, duration: 1.35, ease: 'power4.out', clearProps: 'transform,opacity,visibility' }, '-=0.55')
        }
        if (copy.length) {
          timeline.to(copy, { y: 0, autoAlpha: 1, duration: 1.05, stagger: 0.1, ease: 'power3.out', clearProps: 'transform,opacity,visibility' }, '-=0.75')
        }
        if (cards.length) {
          timeline.to(cards, { y: 0, autoAlpha: 1, duration: 1.2, stagger: 0.14, ease: 'power4.out', clearProps: 'transform,opacity,visibility' }, '-=0.65')
        }
        if (imageFrames.length) {
          timeline.to(
            imageFrames,
            { clipPath: 'inset(0% 0% 0% 0%)', duration: 1.3, stagger: 0.16, ease: 'power3.inOut', clearProps: 'clip-path' },
            cards.length ? '-=1.05' : '-=0.65',
          )
          timeline.to(
            imageElements,
            { '--motion-image-scale': 1, duration: 1.55, stagger: 0.16, ease: 'power3.out', clearProps: '--motion-image-scale' },
            '<',
          )
        }
      })
    }

    const buildParallax = (amount) => {
      queryAll(root, '.project-card__image-wrap[data-motion-image] img').forEach((image) => {
        gsap.fromTo(
          image,
          { '--motion-parallax-y': `${-amount}%` },
          {
            '--motion-parallax-y': `${amount}%`,
            ease: 'none',
            scrollTrigger: {
              trigger: image.closest('[data-motion-image]'),
              start: 'top bottom',
              end: 'bottom top',
              scrub: 1.2,
            },
          },
        )
      })
    }

    html.classList.add('motion-ready')

    const context = gsap.context(() => {
      media.add('(prefers-reduced-motion: reduce)', () => {
        revealEverything()
      })

      media.add('(prefers-reduced-motion: no-preference)', () => {
        try {
          buildOpening()
          buildSectionTimelines()
        } catch (error) {
          console.error('Portfolio motion initialization failed.', error)
          revealEverything()
        }
      })

      media.add('(min-width: 901px) and (prefers-reduced-motion: no-preference)', () => {
        buildParallax(4)
      })

      media.add('(max-width: 900px) and (prefers-reduced-motion: no-preference)', () => {
        buildParallax(1.5)
      })
    }, root)

    return () => {
      window.clearTimeout(openingGuard)
      media.revert()
      context.revert()
      html.classList.remove('motion-ready', 'opening-complete')
    }
  }, [rootRef])
}
