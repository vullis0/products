import { ArrowUpRight } from 'lucide-react'
import { portfolioContent as content } from '../data/content.js'
import { SectionLabel } from './SectionLabel.jsx'

export function CapabilitiesSection() {
  return (
    <section className="section capabilities-section" id="capabilities" data-motion-section>
      <div className="site-shell">
        <div className="section-heading-row" data-motion-label><SectionLabel>{'CAPABILITIES / 03'}</SectionLabel><span className="section-heading-row__line" /><span className="section-heading-row__aside">HOW I BUILD AI SYSTEMS</span></div>
        <div className="capabilities-header"><div className="motion-clip"><h2 data-motion-heading>从问题出发，<em>搭出</em>执行链路。</h2></div><p data-motion-copy>从模型接入到工具安全，让 Agent 在真实约束里保持清晰、可控和可复盘。</p></div>
        <div className="capabilities-grid">{content.capabilities.map((item) => <article className="capability-card" data-motion-card key={item.number}><div className="capability-card__top"><span className="capability-card__number">{item.number}</span><ArrowUpRight size={18} /></div><h3>{item.title}</h3><p>{item.text}</p><div className="capability-card__tags">{item.tags.map((tag) => <span key={tag}>{tag}</span>)}</div></article>)}</div>
      </div>
    </section>
  )
}
