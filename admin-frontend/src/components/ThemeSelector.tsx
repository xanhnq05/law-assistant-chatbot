import { useRef, type KeyboardEvent } from "react";
import { Moon, Palette, Sun } from "lucide-react";

import { useTheme, type ThemeMode } from "@/lib/theme";

const THEME_OPTIONS: {
  id: ThemeMode;
  label: string;
  title: string;
  icon: typeof Palette;
}[] = [
  {
    id: "default",
    label: "Mặc định",
    title: "Giao diện mặc định",
    icon: Palette,
  },
  {
    id: "light",
    label: "Sáng",
    title: "Giao diện sáng",
    icon: Sun,
  },
  {
    id: "dark",
    label: "Tối",
    title: "Giao diện tối",
    icon: Moon,
  },
];

interface ThemeSelectorProps {
  variant?: "compact" | "cards";
  className?: string;
}

export default function ThemeSelector({
  variant = "compact",
  className = "",
}: ThemeSelectorProps) {
  const { theme, setTheme } = useTheme();
  const btnRefs = useRef<Partial<Record<ThemeMode, HTMLButtonElement | null>>>({});

  const handleKeyDown = (e: KeyboardEvent<HTMLButtonElement>, idx: number) => {
    let nextIdx: number | null = null;
    if (e.key === "ArrowRight" || e.key === "ArrowDown") {
      nextIdx = (idx + 1) % THEME_OPTIONS.length;
    } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
      nextIdx = (idx - 1 + THEME_OPTIONS.length) % THEME_OPTIONS.length;
    } else if (e.key === "Home") {
      nextIdx = 0;
    } else if (e.key === "End") {
      nextIdx = THEME_OPTIONS.length - 1;
    }

    if (nextIdx !== null) {
      e.preventDefault();
      const target = THEME_OPTIONS[nextIdx].id;
      setTheme(target);
      btnRefs.current[target]?.focus();
    }
  };

  if (variant === "cards") {
    return (
      <div
        role="radiogroup"
        aria-label="Chọn giao diện Admin Portal"
        data-testid="admin-theme-selector-cards"
        className={`grid grid-cols-1 sm:grid-cols-3 gap-3 ${className}`}
      >
        {THEME_OPTIONS.map((opt, idx) => {
          const Icon = opt.icon;
          const active = theme === opt.id;
          return (
            <button
              key={opt.id}
              ref={(el) => {
                btnRefs.current[opt.id] = el;
              }}
              type="button"
              role="radio"
              aria-checked={active}
              tabIndex={active ? 0 : -1}
              data-theme-option={opt.id}
              onClick={() => setTheme(opt.id)}
              onKeyDown={(e) => handleKeyDown(e, idx)}
              className={`admin-theme-card text-left ${active ? "active" : ""}`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-2 font-semibold text-sm">
                  <Icon className="w-4 h-4 shrink-0" aria-hidden="true" />
                  {opt.label}
                </span>
                {active && (
                  <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-blue-600 text-white">
                    Đang dùng
                  </span>
                )}
              </div>
            </button>
          );
        })}
      </div>
    );
  }

  return (
    <div
      role="radiogroup"
      aria-label="Chọn giao diện"
      data-testid="admin-theme-selector"
      className={`admin-theme-selector ${className}`}
    >
      {THEME_OPTIONS.map((opt, idx) => {
        const Icon = opt.icon;
        const active = theme === opt.id;
        return (
          <button
            key={opt.id}
            ref={(el) => {
              btnRefs.current[opt.id] = el;
            }}
            type="button"
            role="radio"
            aria-checked={active}
            aria-label={`Giao diện ${opt.label}`}
            title={opt.title}
            tabIndex={active ? 0 : -1}
            data-theme-option={opt.id}
            onClick={() => setTheme(opt.id)}
            onKeyDown={(e) => handleKeyDown(e, idx)}
            className={`admin-theme-btn ${active ? "active" : ""}`}
          >
            <Icon className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            <span className="admin-theme-btn-label">{opt.label}</span>
          </button>
        );
      })}
    </div>
  );
}
