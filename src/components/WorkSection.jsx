import { useEffect, useRef, useState } from 'react'
import { ArrowUpRight } from 'lucide-react'
import { portfolioContent as content } from '../data/content.js'
import { SectionLabel } from './SectionLabel.jsx'

const imageWidths = {
  feature: [720, 1200, 1800],
  tall: [520, 900, 1400],
}

const transparentPixel = 'data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs='

const imageUrlAtWidth = (source, width) => {
  const url = new URL(source)
  url.searchParams.set('w', String(width))
  url.searchParams.set('q', '76')
  return url.toString()
}

function DeferredProjectImage({ project }) {
  const imageRef = useRef(null)
  const [shouldLoad, setShouldLoad] = useState(false)
  const widths = imageWidths[project.size] || imageWidths.feature

  useEffect(() => {
    const image = imageRef.current
    if (!image) return undefined
    if (!('IntersectionObserver' in window)) {
      setShouldLoad(true)
      return undefined
    }

    const observer = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return
      setShouldLoad(true)
      observer.disconnect()
    }, { rootMargin: '600px 0px' })
    observer.observe(image)
    return () => observer.disconnect()
  }, [])

  return (
    <img
      ref={imageRef}
      src={shouldLoad ? imageUrlAtWidth(project.image, widths[widths.length - 1]) : transparentPixel}
      srcSet={shouldLoad ? widths.map((width) => `${imageUrlAtWidth(project.image, width)} ${width}w`).join(', ') : undefined}
      sizes={project.size === 'feature' ? '(max-width: 900px) 92vw, 58vw' : '(max-width: 900px) 86vw, 34vw'}
      alt={`${project.title} 项目图`}
      loading="lazy"
      decoding="async"
      fetchPriority="low"
      data-deferred={!shouldLoad}
    />
  )
}

export function WorkSection() {
  return (
    <section className="section work-section" id="work" data-motion-section>
      <div className="site-shell">
        <div className="section-heading-row" data-motion-label>
          <SectionLabel>{'SELECTED SYSTEMS / 02'}</SectionLabel>
          <span className="section-heading-row__line" />
          <span className="section-heading-row__aside">A FEW RECENT DIRECTIONS</span>
        </div>
        <div className="work-intro"><div className="motion-clip"><h2 data-motion-heading>把复杂的 AI，<em>做成</em>可靠的系统。</h2></div><p data-motion-copy>从法规合规到代码智能体，我把模型能力组织成可观测、可恢复、可验证的执行链路。</p></div>
        <div className="projects-grid">
          {content.projects.map((project) => {
            return (
              <article className={`project-card project-card--${project.size}`} data-motion-card key={project.number}>
                <a href="#contact" className="project-card__image-wrap" data-motion-image>
                  <DeferredProjectImage project={project} />
                  <span className="project-card__hover"><span>VIEW PROJECT</span><ArrowUpRight size={20} /></span>
                </a>
                <div className="project-card__meta"><span>{project.number} / {project.category}</span><span>{project.year}</span></div>
                <h3>{project.title}</h3><p>{project.description}</p>
              </article>
            )
          })}
        </div>
      </div>
    </section>
  )
}
