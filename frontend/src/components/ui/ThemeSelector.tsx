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
    title: "Giao diện mặc định (Navy & Vàng đồng)",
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
  compact?: boolean;
  className?: string;
}

export default function ThemeSelector({
  compact = false,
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

  return (
    <div
      role="radiogroup"
      aria-label="Chọn giao diện"
      data-testid="theme-selector"
      className={`theme-selector${compact ? " compact" : ""}${className ? ` ${className}` : ""}`}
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
            className={`theme-selector-btn${active ? " active" : ""}`}
          >
            <Icon width={14} height={14} aria-hidden="true" />
            <span className="theme-selector-label">{opt.label}</span>
          </button>
        );
      })}
    </div>
  );
}
