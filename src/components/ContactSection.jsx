import { ArrowUpRight, ArrowUp } from 'lucide-react'
import { portfolioContent as content } from '../data/content.js'
import { SectionLabel } from './SectionLabel.jsx'

export function ContactSection() {
  const { contact } = content
  return (
    <section className="contact-section" id="contact" data-motion-section>
      <span className="contact-section__wipe" data-motion-contact-wipe aria-hidden="true" />
      <div className="site-shell contact-section__shell">
        <div className="section-heading-row section-heading-row--light" data-motion-label><SectionLabel inverted>{contact.label}</SectionLabel><span className="section-heading-row__line" /><span className="section-heading-row__aside">LET&apos;S MAKE SOMETHING SPECIFIC</span></div>
        <div className="contact-layout"><div><div className="motion-clip"><h2 data-motion-heading>{contact.title.split('\n').map((line) => <span key={line}>{line}</span>)}</h2></div><p data-motion-copy>{contact.description}</p></div><div className="contact-details" data-motion-card><span className="contact-details__label">DIRECT LINE</span><a className="contact-email" href={`mailto:${contact.email}`}>{contact.email}<ArrowUpRight size={21} /></a><a className="contact-phone" href={`tel:${contact.phone}`}>{contact.phone}</a><div className="contact-links">{contact.socials.map((social) => <a key={social.label} href={social.href} target="_blank" rel="noreferrer">{social.label}<ArrowUpRight size={15} /></a>)}</div></div></div>
        <footer className="contact-footer" data-motion-card><span>VULLIS/AI DESIGNER</span><span>{contact.city} / © 2026</span><a href="#top">BACK TO TOP <ArrowUp size={15} /></a></footer>
      </div>
    </section>
  )
}
