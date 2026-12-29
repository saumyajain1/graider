import { keys } from '../../api/queries'
import { useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import {
  useState,
  useEffect,
  useRef,
  useSyncExternalStore,
  type ComponentProps,
  type PropsWithChildren,
} from 'react'
import { Link, NavLink, useLocation } from 'react-router-dom'

import { getAssignment } from '../../api/assignments'
import { ProfileMenu } from './ProfileMenu'
import { PublicLinks } from '../PublicLinks'
import { AIJobsPanel } from '../AIJobsPanel'

import { Icon } from '../Icon'

const desktop = window.matchMedia('(min-width: 64rem)')
function subscribeToWidth(update: () => void) {
  desktop.addEventListener('change', update)
  return () => desktop.removeEventListener('change', update)
}

type NavigationItem = {
  icon: ComponentProps<typeof Icon>['name']
  label: string
  to: string | null
}

function getAssignmentId(pathname: string) {
  const match = pathname.match(/\/assignments\/(\d+)/)
  return match?.[1] ?? null
}

export function AppShell({ children }: PropsWithChildren) {
  const [collapsed, setCollapsed] = useState(
    () => localStorage.getItem('navigation-collapsed') === 'yes',
  )
  const wide = useSyncExternalStore(subscribeToWidth, () => desktop.matches)
  const [drawer, setDrawer] = useState(false)
  const expanded = wide ? !collapsed : drawer
  const toggle = useRef<HTMLButtonElement>(null)
  const location = useLocation()
  useEffect(() => {
    setDrawer(false)
  }, [location.pathname, wide])

  useEffect(() => {
    if (!drawer) return
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setDrawer(false)
        toggle.current?.focus()
      }
    }
    document.addEventListener('keydown', escape)
    return () => document.removeEventListener('keydown', escape)
  }, [drawer])
  const assignmentId = getAssignmentId(location.pathname)

  const { data: assignment } = useQuery({
    queryKey: keys.assignment(assignmentId),
    queryFn: () => getAssignment(assignmentId!),
    enabled: Boolean(assignmentId),
  })
  const reviewRequired = assignment?.approval_pending

  const navItems: NavigationItem[] = [
    { icon: 'dashboard', label: 'Dashboard', to: '/' },
    ...[
      { icon: 'overview' as const, label: 'Assignment overview', path: 'overview' },
      { icon: 'questions' as const, label: 'Questions', path: 'questions' },
      { icon: 'answers' as const, label: 'Reference answers', path: 'reference-answers' },
      { icon: 'rubric' as const, label: 'Rubric', path: 'rubric' },
      { icon: 'submissions' as const, label: 'Submissions', path: 'submissions' },
    ].map(({ label, path, icon }) => ({
      icon,
      label,
      to:
        assignmentId && (!reviewRequired || path === 'overview' || path === 'questions')
          ? `/assignments/${assignmentId}/${path}`
          : null,
    })),
  ]

  const pageTitle =
    location.pathname === '/'
      ? 'Dashboard'
      : location.pathname === '/profile'
        ? 'Your account'
        : location.pathname.includes('/review/')
          ? 'Student review'
          : location.pathname.endsWith('/reference-answers')
            ? 'Reference answers'
            : location.pathname.endsWith('/rubric')
              ? 'Rubric builder'
              : location.pathname.endsWith('/submissions')
                ? 'Submissions'
                : location.pathname.endsWith('/questions')
                  ? 'Question setup'
                  : location.pathname === '/assignments/new'
                    ? 'Create assignment'
                    : 'Assignment overview'

  useEffect(() => {
    document.title = `${pageTitle} | Graider`
  }, [pageTitle])

  return (
    <div className="min-h-screen text-white">
      {!wide && drawer && (
        <div
          className="fixed inset-0 z-40 bg-slate-950/50"
          aria-hidden="true"
          onClick={() => setDrawer(false)}
        />
      )}
      <button
        type="button"
        ref={toggle}
        aria-label={expanded ? 'Hide navigation' : 'Show navigation'}
        aria-expanded={expanded}
        aria-controls="workspace-navigation"
        className="fixed top-4 left-3 z-[52] grid size-11 place-items-center rounded-xl bg-[#1c102b] text-white hover:bg-fuchsia-900 lg:top-6"
        onClick={() => {
          if (!wide) {
            setDrawer(!drawer)
            return
          }
          setCollapsed(!collapsed)
          localStorage.setItem('navigation-collapsed', collapsed ? 'no' : 'yes')
        }}
      >
        <Icon name="menu" className="size-6" />
      </button>
      <aside
        id="workspace-navigation"
        {...(!wide && !drawer ? { inert: '' } : {})}
        className={clsx(
          'fixed inset-y-0 left-0 z-[51] overflow-x-hidden overflow-y-auto border-r border-white/10 bg-[#261637] transition-[width,transform] duration-300 ease-in-out motion-reduce:transition-none',
          expanded
            ? 'w-[min(17rem,90vw)]'
            : 'w-[min(17rem,90vw)] -translate-x-full lg:w-[4.25rem] lg:translate-x-0',
        )}
      >
        <div className="w-[min(17rem,90vw)] px-3 pt-4 pb-8 lg:pt-6">
          <Link
            to="/"
            tabIndex={expanded ? 0 : -1}
            aria-hidden={!expanded}
            className={clsx('ml-14 flex h-11 items-center', !expanded && 'invisible')}
          >
            <span className="font-['Space_Grotesk'] text-3xl font-bold">Graider</span>
          </Link>

          <nav aria-label="Workspace" className="mt-7 grid gap-2">
            {navItems.map((item) =>
              item.to ? (
                <NavLink
                  key={item.label}
                  aria-label={item.label}
                  to={item.to}
                  title={expanded ? undefined : item.label}
                  onClick={() => setDrawer(false)}
                  className={({ isActive }) =>
                    clsx(
                      'flex h-11 items-center gap-3 rounded-xl px-3 text-sm font-medium transition-colors',
                      isActive
                        ? 'bg-white text-slate-950 shadow-lg'
                        : 'border border-white/10 text-fuchsia-50/80 hover:border-white/25 hover:bg-white/10',
                    )
                  }
                  end={item.to === '/'}
                >
                  <Icon name={item.icon} className="size-5 shrink-0" />
                  <span
                    className={clsx(
                      'whitespace-nowrap transition-opacity motion-reduce:transition-none',
                      !expanded && 'opacity-0',
                    )}
                  >
                    {item.label}
                  </span>
                </NavLink>
              ) : (
                <button
                  key={item.label}
                  aria-label={item.label}
                  type="button"
                  disabled
                  title={
                    reviewRequired
                      ? 'Approve flagged items in Questions first.'
                      : 'Open an assignment to use this page.'
                  }
                  className="flex h-11 items-center gap-3 rounded-xl px-3 text-left text-sm text-slate-400/70 cursor-not-allowed"
                >
                  <Icon name={item.icon} className="size-5 shrink-0" />
                  <span
                    className={clsx(
                      'whitespace-nowrap transition-opacity motion-reduce:transition-none',
                      !expanded && 'opacity-0',
                    )}
                  >
                    {item.label}
                  </span>
                </button>
              ),
            )}
          </nav>
          <div hidden={!expanded} className="mt-8 border-t border-white/10 pt-6 text-fuchsia-50/80">
            <PublicLinks />
          </div>
        </div>
      </aside>

      <div
        className={clsx(
          'min-w-0 px-3 py-4 transition-[margin] duration-300 ease-in-out motion-reduce:transition-none md:px-6 md:py-6',
          collapsed ? 'lg:ml-[4.25rem]' : 'lg:ml-[17rem]',
        )}
        {...(!wide && drawer ? { inert: '' } : {})}
      >
        <div className="mx-auto flex min-h-[calc(100vh-3rem)] min-w-0 flex-col gap-4">
          <header className="glass-panel flex flex-col gap-4 pr-4 pl-14 py-4 lg:px-6 lg:py-5 md:flex-row md:items-center md:justify-between">
            <div>
              <p className="text-xs font-semibold tracking-[0.2em] text-fuchsia-100/60 uppercase">
                {assignmentId ? 'Assignment workspace' : 'Your workspace'}
              </p>
              <h2 className="mt-2 font-['Space_Grotesk'] text-2xl font-bold">{pageTitle}</h2>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              {assignmentId ? (
                <div className="rounded-full border border-white/15 bg-white/10 px-4 py-2 text-sm text-fuchsia-50/80">
                  Assignment #{assignmentId}
                </div>
              ) : null}
              <AIJobsPanel />
              <ProfileMenu />
            </div>
          </header>

          <main
            id="main-content"
            className="app-card min-h-[calc(100vh-10rem)] min-w-0 flex-1 p-6 md:p-8"
          >
            {children}
          </main>
        </div>
      </div>
    </div>
  )
}
