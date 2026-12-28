import type { SVGProps } from 'react'

export function Icon({
  name,
  className = 'h-4 w-4 shrink-0',
  ...props
}: SVGProps<SVGSVGElement> & {
  name:
    | 'menu'
    | 'dashboard'
    | 'overview'
    | 'questions'
    | 'answers'
    | 'rubric'
    | 'submissions'
    | 'back'
    | 'forward'
    | 'sparkles'
    | 'account'
    | 'logout'
    | 'spinner'
}) {
  const paths = {
    menu: 'M3 5h18M3 12h18M3 19h18',
    dashboard: 'M3 3h7v8H3zM14 3h7v5h-7zM3 15h7v6H3zM14 12h7v9h-7z',
    overview: 'M5 2h9l5 5v15H5zM14 2v6h5M9 12h6M9 16h5',
    questions: 'M8 8a4 4 0 1 1 6 3.5Q12 12.5 12 15M12 19v.1M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0Z',
    answers: 'M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14M14.5 11l2 2 3-4',
    rubric: 'M3 6l2 2 3-4M11 6h10M3 12l2 2 3-4M11 12h10M3 18l2 2 3-4M11 18h10',
    submissions: 'M4 3h16v12H4zM8 7h8M8 11h5M2 11v9h20v-9',
    back: 'M19 12H5m7-7-7 7 7 7',
    forward: 'M5 12h14m-7-7 7 7-7 7',
    sparkles: 'm12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3Zm7 0v4m-2-2h4',
    account: 'M20 21v-2a7 7 0 0 0-14 0v2M12 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z',
    logout: 'M9 3H4v18h5m7-15 6 6-6 6M9 12h13',
    spinner: 'M21 12a9 9 0 1 1-9-9',
  }
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`${className} ${name === 'spinner' ? 'animate-spin motion-reduce:animate-none' : ''}`}
      {...props}
    >
      <path d={paths[name]} />
    </svg>
  )
}
