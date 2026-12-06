import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import WorkspaceSwitcher from '../WorkspaceSwitcher'
import { HomeIcon, KnowledgeIcon, RecordsIcon, ResearchIcon, SettingsIcon, type IconProps } from './icons'

const GO_TO: { to: string; label: string; Icon: (props: IconProps) => ReactNode }[] = [
  { to: '/', label: 'For you', Icon: HomeIcon },
  { to: '/research', label: 'Research', Icon: ResearchIcon },
  { to: '/knowledge', label: 'Knowledge', Icon: KnowledgeIcon },
  { to: '/records', label: 'Records', Icon: RecordsIcon },
  { to: '/settings', label: 'Settings', Icon: SettingsIcon },
]

export interface SearchDialogProps {
  /** Open state, owned by the caller (TopBar); the dialog mounts when true. */
  open: boolean
  onClose: () => void
}

/** ⌘K / Ctrl+K dialog: ask a question or jump to an area. */
export default function SearchDialog({ open, onClose }: SearchDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const navigate = useNavigate()
  const [question, setQuestion] = useState('')

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog || !open) return
    if (typeof dialog.showModal === 'function') dialog.showModal()
    else dialog.setAttribute('open', '') // jsdom and any non-modal fallback
  }, [open])

  useEffect(() => {
    if (!open) return
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', handleKeyDown)
    return () => document.removeEventListener('keydown', handleKeyDown)
  }, [open, onClose])

  if (!open) return null

  function submit(event: FormEvent) {
    event.preventDefault()
    const text = question.trim()
    if (!text) return
    navigate(`/?ask=${encodeURIComponent(text)}`)
    onClose()
  }

  return (
    <dialog
      ref={dialogRef}
      className="search-dialog"
      aria-labelledby="search-dialog-title"
      onCancel={onClose}
      onClick={(event) => {
        // Click on the backdrop (the dialog box itself, not its contents).
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <h2 id="search-dialog-title" className="search-dialog-title">
        Ask or jump
      </h2>

      <form className="search-ask" onSubmit={(event) => void submit(event)}>
        <label className="visually-hidden" htmlFor="search-ask-input">
          Ask about your health
        </label>
        <input
          id="search-ask-input"
          className="search-ask-input"
          type="text"
          maxLength={400}
          placeholder="Ask about your health…"
          autoComplete="off"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
        />
        <button type="submit" className="search-ask-submit">
          Ask
        </button>
      </form>

      <h3 className="search-section-title">Go to</h3>
      <ul className="search-links">
        {GO_TO.map(({ to, label, Icon }) => (
          <li key={to}>
            <Link to={to} onClick={onClose}>
              <Icon />
              <span>{label}</span>
            </Link>
          </li>
        ))}
      </ul>

      <h3 className="search-section-title">Workspace</h3>
      <WorkspaceSwitcher />
    </dialog>
  )
}
