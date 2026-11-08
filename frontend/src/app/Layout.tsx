import { Bookmark, Clapperboard, Film, Flame, Home, Search, Settings, Tv } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router";

const links = [
  { to: "/", label: "Home", icon: Home },
  { to: "/movies", label: "Movies", icon: Film },
  { to: "/series", label: "Series", icon: Tv },
  { to: "/documentaries", label: "Documentaries", icon: Clapperboard },
  { to: "/my-list", label: "My List", icon: Bookmark },
];

function useScrolled(): boolean {
  const [scrolled, setScrolled] = useState(false);
  useEffect(() => {
    const update = () => setScrolled(window.scrollY > 16);
    update();
    window.addEventListener("scroll", update, { passive: true });
    return () => window.removeEventListener("scroll", update);
  }, []);
  return scrolled;
}

export function Layout() {
  const scrolled = useScrolled();
  const { pathname } = useLocation();

  useEffect(() => {
    window.scrollTo({ top: 0, behavior: "instant" });
  }, [pathname]);

  return (
    <div className="flex min-h-dvh flex-col">
      <a
        href="#main"
        className="sr-only z-50 rounded bg-glow px-3 py-2 text-ink focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
      >
        Skip to content
      </a>
      <header
        className={`fixed inset-x-0 top-0 z-40 transition-colors duration-300 ${
          scrolled ? "bg-ink/90 backdrop-blur-md" : "bg-gradient-to-b from-ink/80 to-transparent"
        }`}
      >
        <div className="flex h-16 items-center gap-8 px-4 md:px-10">
          <Link to="/" aria-label="FrameFlow home" className="flex items-center gap-2">
            <Flame aria-hidden className="size-6 fill-glow text-glow" />
            <span className="font-display text-xl font-bold tracking-tight">FrameFlow</span>
          </Link>
          <nav aria-label="Primary" className="hidden items-center gap-6 md:flex">
            {links.map(({ to, label }) => (
              <NavLink
                key={to}
                to={to}
                end={to === "/"}
                className={({ isActive }) =>
                  `text-sm transition-colors hover:text-paper ${
                    isActive ? "font-semibold text-paper" : "text-muted"
                  }`
                }
              >
                {label}
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-1">
            <Link
              to="/search"
              aria-label="Search"
              className="rounded-full p-2 text-muted transition hover:bg-paper/10 hover:text-paper"
            >
              <Search aria-hidden className="size-5" />
            </Link>
            <Link
              to="/settings"
              aria-label="Settings"
              className="rounded-full p-2 text-muted transition hover:bg-paper/10 hover:text-paper"
            >
              <Settings aria-hidden className="size-5" />
            </Link>
          </div>
        </div>
      </header>

      <main id="main" className="flex-1 pb-20 md:pb-0">
        <Outlet />
      </main>

      <nav
        aria-label="Primary mobile"
        className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-5 border-t border-line bg-ink/95 pb-[env(safe-area-inset-bottom)] backdrop-blur-md md:hidden"
      >
        {links.map(({ to, label, icon: Icon }) => (
          <NavLink
            key={to}
            to={to}
            end={to === "/"}
            className={({ isActive }) =>
              `flex flex-col items-center gap-1 py-2 text-[10px] ${
                isActive ? "text-glow" : "text-faint"
              }`
            }
          >
            <Icon aria-hidden className="size-5" />
            {label === "Documentaries" ? "Docs" : label}
          </NavLink>
        ))}
      </nav>
    </div>
  );
}
