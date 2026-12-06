import { Link } from 'react-router-dom'
import type { AnchorHTMLAttributes, ButtonHTMLAttributes } from 'react'

export type ButtonVariant = 'primary' | 'secondary' | 'quiet'
export type ButtonSize = 'md' | 'sm'

function btnClass(variant: ButtonVariant, size: ButtonSize, extra?: string) {
  return ['btn', `btn--${variant}`, size === 'sm' ? 'btn--sm' : null, extra].filter(Boolean).join(' ')
}

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant
  size?: ButtonSize
}

export function Button({ variant = 'primary', size = 'md', type = 'button', className, ...rest }: ButtonProps) {
  return <button type={type} {...rest} className={btnClass(variant, size, className)} />
}

export interface ButtonLinkProps extends Omit<AnchorHTMLAttributes<HTMLAnchorElement>, 'href'> {
  to: string
  variant?: ButtonVariant
  size?: ButtonSize
}

export function ButtonLink({ to, variant = 'primary', size = 'md', className, ...rest }: ButtonLinkProps) {
  return <Link to={to} {...rest} className={btnClass(variant, size, className)} />
}

export default Button
