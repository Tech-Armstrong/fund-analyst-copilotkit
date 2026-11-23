"use client";

/**
 * Abstract market forms flanking the landing hero: a rising dotted column
 * field with a gain curve on the left, a falling one on the right. Built
 * from plotted geometry rather than illustration, in the same dot language
 * as the hero's background field — green for the advance, red for the
 * decline, matching the app's own semantic tokens.
 *
 * Purely decorative: aria-hidden, no pointer events, hidden when the
 * viewport is too narrow to frame the hero.
 */

const GRID = 13; // dot pitch
const DOT = 2.1;

/** Column heights as fractions of the panel, low→high (reversed for fall). */
const PROFILE = [0.16, 0.24, 0.2, 0.34, 0.42, 0.38, 0.54, 0.66, 0.6, 0.78, 0.92];

function DotColumns({ rising, fillId }: { rising: boolean; fillId: string }) {
  const W = 260;
  const H = 400;
  const cols = PROFILE.length;
  const colW = W / cols;
  const dots: React.ReactNode[] = [];

  const topY = (i: number) => {
    // Mirror the profile for the falling side so it descends outward.
    const idx = rising ? i : cols - 1 - i;
    return H - PROFILE[idx] * H;
  };
  const colX = (i: number) => colW * i + colW / 2;

  PROFILE.forEach((_, i) => {
    const x = colX(i);
    const top = topY(i);
    for (let y = H - DOT; y > top; y -= GRID) {
      dots.push(<circle key={`${i}-${y}`} cx={x} cy={y} r={DOT} />);
    }
  });

  const pts = PROFILE.map((_, i) => `${colX(i)},${topY(i)}`).join(" ");
  // Close the trend line down to the baseline for a soft area fill.
  const areaPts = `${colX(0)},${H} ${pts} ${colX(cols - 1)},${H}`;
  // Emphasize where the trend ends — the extreme of the move.
  const endI = rising ? cols - 1 : 0;

  return (
    <>
      <polygon points={areaPts} fill={`url(#${fillId})`} />
      <g fill="currentColor">{dots}</g>
      <polyline
        points={pts}
        fill="none"
        stroke="currentColor"
        strokeWidth="3"
        strokeLinecap="round"
        strokeLinejoin="round"
        opacity="0.85"
      />
      <circle cx={colX(endI)} cy={topY(endI)} r="5.5" fill="currentColor" />
      <circle
        cx={colX(endI)}
        cy={topY(endI)}
        r="10"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        opacity="0.45"
      />
    </>
  );
}

export function MarketMascots() {
  return (
    <>
      <div className="mascot mascot-up" aria-hidden="true">
        <svg viewBox="0 0 260 400" preserveAspectRatio="xMinYMax meet">
          <defs>
            <linearGradient id="fade-up" x1="0" y1="0" x2="1" y2="0">
              <stop offset="0%" stopColor="#fff" stopOpacity="1" />
              <stop offset="70%" stopColor="#fff" stopOpacity="0.6" />
              <stop offset="100%" stopColor="#fff" stopOpacity="0" />
            </linearGradient>
            <mask id="mask-up">
              <rect width="260" height="400" fill="url(#fade-up)" />
            </mask>
            <linearGradient id="area-up" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="currentColor" stopOpacity="0.3" />
              <stop offset="100%" stopColor="currentColor" stopOpacity="0" />
            </linearGradient>
          </defs>
          <g mask="url(#mask-up)">
            <DotColumns rising fillId="area-up" />
          </g>
        </svg>
      </div>

      <div className="mascot mascot-down" aria-hidden="true">
        <svg viewBox="0 0 260 400" preserveAspectRatio="xMaxYMax meet">
          <defs>
            <linearGradient id="fade-down" x1="1" y1="0" x2="0" y2="0">
              <stop offset="0%" stopColor="#fff" stopOpacity="1" />
              <stop offset="70%" stopColor="#fff" stopOpacity="0.6" />
              <stop offset="100%" stopColor="#fff" stopOpacity="0" />
            </linearGradient>
            <mask id="mask-down">
              <rect width="260" height="400" fill="url(#fade-down)" />
            </mask>
            <linearGradient id="area-down" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="currentColor" stopOpacity="0.3" />
              <stop offset="100%" stopColor="currentColor" stopOpacity="0" />
            </linearGradient>
          </defs>
          <g mask="url(#mask-down)">
            <DotColumns rising={false} fillId="area-down" />
          </g>
        </svg>
      </div>
    </>
  );
}
