import { ArrowUpRight, Mail } from 'lucide-react'
import { portfolioContent as content } from '../data/content.js'
import { SectionLabel, ArrowUpRight as ArrowMark } from './SectionLabel.jsx'

export function AboutSection() {
  const { about, stats } = content
  return (
    <section className="section about-section" id="about" data-motion-section>
      <div className="site-shell">
        <div className="section-heading-row" data-motion-label>
          <SectionLabel>{about.label}</SectionLabel>
          <span className="section-heading-row__line" />
          <span className="section-heading-row__aside">A SHORT NOTE ON THE PRACTICE</span>
        </div>

        <div className="about-grid">
          <figure className="portrait-frame" data-motion-image>
            <img src={about.portrait} alt="vullis 个人头像" loading="lazy" decoding="async" />
            <figcaption><span>VULLIS / 2026</span><span>AI APPLICATION DEVELOPER</span></figcaption>
          </figure>
          <div className="about-copy">
            <div className="motion-clip"><h2 data-motion-heading>{about.title}</h2></div>
            <p className="about-copy__intro" data-motion-copy>{about.intro}</p>
            <p className="about-copy__detail" data-motion-copy>{about.detail}</p>
            <a className="text-link" data-motion-copy href={`mailto:${about.email}`}><Mail size={16} />{about.email}<ArrowUpRight size={15} /></a>
            <div className="social-list" data-motion-copy>{about.socials.map((social) => <a key={social.label} href={social.href} target="_blank" rel="noreferrer">{social.label}<ArrowMark /></a>)}</div>
          </div>
        </div>

        <div className="stats-row">{stats.map((stat) => <div className="stat" data-motion-card key={stat.label}><strong>{stat.value}</strong><span>{stat.label}</span></div>)}</div>
      </div>
    </section>
  )
}
