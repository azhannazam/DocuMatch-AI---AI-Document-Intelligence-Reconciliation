import { Ellipsis, PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router";
import { useIsDesktop, useIsPhone } from "../hooks/useMediaQuery";
import { BatchSwitcher } from "./BatchSwitcher";
import { Brand, BrandMark } from "./Brand";
import { iconButtonClass } from "./buttonStyles";
import { cx } from "./cx";
import { useLiveUpdates } from "../api/live";
import {
  batchesItem,
  otherItems,
  useBatchNavigation,
  useCurrentBatch,
  type NavItem,
} from "./navigation";
import { SystemStatus } from "./SystemStatus";
import { usePopover } from "./usePopover";
import { UserMenu } from "./UserMenu";

export function AppShell() {
  const isPhone = useIsPhone();
  const isDesktop = useIsDesktop();
  const [expanded, setExpanded] = useState(false);
  const mainRef = useRef<HTMLElement>(null);
  const { pathname } = useLocation();
  const previousPath = useRef(pathname);

  useLiveUpdates(useCurrentBatch()?.id);

  // Screen readers and keyboards start at the new page instead of staying in the menu.
  useEffect(() => {
    if (previousPath.current === pathname) return;
    previousPath.current = pathname;
    window.scrollTo(0, 0);
    mainRef.current?.focus({ preventScroll: true });
  }, [pathname]);

  const wide = isDesktop || expanded;
  return (
    <div className="flex min-h-dvh">
      <a
        href="#main"
        className="fixed top-2 left-2 z-50 -translate-y-20 rounded-md bg-accent px-4 py-2 font-medium text-white focus:translate-y-0"
      >
        Skip to content
      </a>
      {!isPhone && <Sidebar wide={wide} />}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex items-center gap-2 border-b border-line bg-surface px-4 pt-[max(0.375rem,env(safe-area-inset-top,0px))] pb-1.5 md:px-6">
          {isPhone && <BrandMark className="size-7 shrink-0" />}
          {!isPhone && !isDesktop && (
            <button
              type="button"
              aria-expanded={expanded}
              aria-label="Show menu labels"
              onClick={() => setExpanded(!expanded)}
              className={cx(iconButtonClass, "-ml-2")}
            >
              {expanded ? <PanelLeftClose aria-hidden /> : <PanelLeftOpen aria-hidden />}
            </button>
          )}
          <BatchSwitcher />
          <div className="ml-auto flex shrink-0 items-center gap-1">
            <SystemStatus />
            <UserMenu />
          </div>
        </header>
        {isPhone && <BatchTabs />}
        <main
          id="main"
          ref={mainRef}
          tabIndex={-1}
          className="mx-auto w-full max-w-6xl flex-1 px-4 pt-5 md:px-8 md:py-7"
        >
          <Outlet />
        </main>
      </div>
      {isPhone && <TabBar />}
    </div>
  );
}

function Sidebar({ wide }: { wide: boolean }) {
  const batch = useBatchNavigation();
  return (
    <aside
      className={cx(
        "sticky top-0 flex h-dvh shrink-0 flex-col overflow-y-auto border-r border-line bg-sunken py-3",
        wide ? "w-56 px-3" : "w-16 px-2",
      )}
    >
      <div className={cx("mb-5 flex h-8 items-center", wide ? "px-2" : "justify-center")}>
        {wide ? <Brand /> : <BrandMark />}
      </div>
      <nav aria-label="Main" className="flex flex-1 flex-col gap-0.5">
        <SideLink {...batchesItem} end wide={wide} />
        {batch && (
          <div className="my-2 flex flex-col gap-0.5 border-y border-line py-2">
            {wide && (
              <p className="truncate px-2.5 pb-1 text-sm text-muted" title={batch.name}>
                {batch.name}
              </p>
            )}
            {batch.items.map((item) => (
              <SideLink key={item.to} {...item} wide={wide} />
            ))}
          </div>
        )}
        {otherItems.map((item) => (
          <SideLink key={item.to} {...item} wide={wide} />
        ))}
      </nav>
    </aside>
  );
}

function SideLink({ to, label, icon: Icon, end, contains, wide }: NavItem & { wide: boolean }) {
  return (
    <NavLink
      to={to}
      end={end}
      title={wide ? undefined : label}
      className={({ isActive }) =>
        cx(
          "flex min-h-9 items-center gap-2.5 rounded-md px-2.5 pointer-coarse:min-h-11",
          !wide && "justify-center",
          isActive || contains ? "bg-accent font-medium text-white" : "hover:bg-line",
        )
      }
    >
      <Icon aria-hidden className="size-4.5 shrink-0" />
      <span className={wide ? undefined : "sr-only"}>{label}</span>
    </NavLink>
  );
}

/** Phone: pages of the open batch, under the top bar. */
function BatchTabs() {
  const batch = useBatchNavigation();
  if (!batch) return null;
  return (
    // Scrolls sideways inside itself when the batch has more pages than fit.
    <nav
      aria-label="Batch pages"
      className="flex overflow-x-auto overscroll-x-contain border-b border-line bg-surface px-2"
    >
      {batch.items
        .filter((item) => !item.bottom)
        .map(({ to, label, end, contains }) => (
          <NavLink
            key={to}
            to={to}
            end={end}
            className={({ isActive }) =>
              cx(
                "flex min-h-11 flex-auto shrink-0 items-center justify-center border-b-2 px-2 whitespace-nowrap focus-visible:-outline-offset-2",
                isActive || contains
                  ? "border-accent font-semibold text-accent"
                  : "border-transparent",
              )
            }
          >
            {label}
          </NavLink>
        ))}
    </nav>
  );
}

const tabClass = (marked: boolean) =>
  cx(
    "flex h-[calc(var(--tabbar)-1px)] min-w-0 flex-auto flex-col items-center justify-center gap-0.5 px-1 text-sm focus-visible:-outline-offset-2",
    marked ? "font-semibold text-accent" : "text-muted",
  );

/** Phone: the main places, the review pages of the open batch, and "More" (spec 8.1). */
function TabBar() {
  const batch = useBatchNavigation();
  const inBatch = useCurrentBatch() !== undefined;
  const { pathname } = useLocation();
  const review = batch?.items.filter((item) => item.bottom) ?? [];
  // "Batches" stays marked in a batch, unless one of the batch's review pages is open.
  const inReview = review.some((item) => item.contains || pathname.startsWith(item.to));
  return (
    <nav
      aria-label="Main"
      className="fixed inset-x-0 bottom-0 z-20 flex border-t border-line bg-surface pb-(--safe-bottom)"
    >
      {[batchesItem, ...review].map(({ to, label, icon: Icon, contains }) => (
        <NavLink
          key={to}
          to={to}
          // In a review page, Batches is not the open page.
          end={to === batchesItem.to && inReview}
          className={({ isActive }) => {
            const marked =
              to === batchesItem.to ? (isActive || inBatch) && !inReview : isActive || contains;
            return tabClass(marked === true);
          }}
        >
          <Icon aria-hidden className="size-5" />
          <span className="max-w-full truncate">{label}</span>
        </NavLink>
      ))}
      <MoreMenu />
    </nav>
  );
}

/**
 * Phone: Evaluation, Audit and Settings, which do not fit in the tab bar. A disclosure with a list
 * of ordinary links, not a menu: links are reached with Tab like everywhere else.
 */
function MoreMenu() {
  const { pathname } = useLocation();
  const { open, setOpen, rootRef, triggerRef, panelId } = usePopover();
  const here = otherItems.find((item) => pathname.startsWith(item.to));

  // Also closes when the page changes some other way, e.g. with the browser's Back button.
  useEffect(() => setOpen(false), [pathname, setOpen]);

  return (
    <div ref={rootRef} className="relative flex min-w-0 flex-auto">
      <button
        ref={triggerRef}
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen(!open)}
        className={cx(tabClass(here !== undefined), "w-full")}
      >
        <Ellipsis aria-hidden className="size-5" />
        <span className="max-w-full truncate">
          More
          {here && <span className="sr-only">, {here.label} is open</span>}
        </span>
      </button>
      <ul
        id={panelId}
        hidden={!open}
        aria-label="More pages"
        className="absolute right-1 bottom-full z-40 mb-1 w-52 rounded-lg border border-line bg-surface p-1 shadow-float"
      >
        {otherItems.map(({ to, label, icon: Icon }) => (
          <li key={to}>
            <NavLink
              to={to}
              onClick={() => setOpen(false)}
              className={({ isActive }) =>
                cx(
                  "flex min-h-11 items-center gap-2.5 rounded-md px-2.5 hover:bg-sunken",
                  isActive && "font-semibold text-accent",
                )
              }
            >
              <Icon aria-hidden className="size-4.5" />
              {label}
            </NavLink>
          </li>
        ))}
      </ul>
    </div>
  );
}
