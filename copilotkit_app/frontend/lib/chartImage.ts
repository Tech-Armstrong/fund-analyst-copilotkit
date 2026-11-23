// Turn a rendered chart card (.viz-card: Recharts SVGs + HTML title, labels
// and legend) into a PNG, entirely in the browser.
//
// Every <svg> in the card is serialised and drawn onto a canvas at the spot
// it occupies on screen; the HTML text around it (title, chart label, legend
// entries) is redrawn with the same font and colour. The result looks like
// the card, at `scale`x resolution for crisp slides.

const TEXT_SELECTOR = ".viz-title, .viz-chart-label, .recharts-legend-item-text";

function loadSvg(svg: SVGSVGElement, width: number, height: number): Promise<HTMLImageElement> {
  const clone = svg.cloneNode(true) as SVGSVGElement;
  clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  clone.setAttribute("width", String(width));
  clone.setAttribute("height", String(height));
  // Fonts / colours that come from CSS rather than attributes.
  const cs = getComputedStyle(svg);
  clone.setAttribute("style", `font-family:${cs.fontFamily};color:${cs.color}`);
  const xml = new XMLSerializer().serializeToString(clone);
  const url = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(xml);
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("could not render chart SVG"));
    img.src = url;
  });
}

export async function chartCardToPng(card: HTMLElement, scale = 2): Promise<Blob> {
  const box = card.getBoundingClientRect();
  const canvas = document.createElement("canvas");
  canvas.width = Math.ceil(box.width * scale);
  canvas.height = Math.ceil(box.height * scale);
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("canvas unavailable");
  ctx.scale(scale, scale);

  // Card background (fall back to the page's, then white).
  const bg =
    [getComputedStyle(card).backgroundColor, getComputedStyle(document.body).backgroundColor].find(
      (c) => c && c !== "transparent" && c !== "rgba(0, 0, 0, 0)"
    ) ?? "#ffffff";
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, box.width, box.height);

  // Charts and legend icons. Skip anything inside our own buttons.
  const svgs = [...card.querySelectorAll("svg")].filter(
    (s) => !s.closest("button") && !s.parentElement?.closest("svg")
  ) as SVGSVGElement[];
  for (const svg of svgs) {
    const r = svg.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const img = await loadSvg(svg, r.width, r.height);
    ctx.drawImage(img, r.left - box.left, r.top - box.top, r.width, r.height);
  }

  // HTML text: title, "Trend — NAV (₹)" labels, legend entries.
  ctx.textBaseline = "middle";
  card.querySelectorAll<HTMLElement>(TEXT_SELECTOR).forEach((el) => {
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    ctx.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
    ctx.fillStyle = cs.color;
    ctx.fillText(el.textContent ?? "", r.left - box.left, r.top - box.top + r.height / 2);
  });

  return new Promise((resolve, reject) =>
    canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("PNG encoding failed"))), "image/png")
  );
}

export function downloadBlob(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** Put a PNG on the clipboard (needs a secure context: https or localhost). */
export async function copyPngToClipboard(blob: Blob): Promise<void> {
  if (!navigator.clipboard || typeof ClipboardItem === "undefined") {
    throw new Error("clipboard images not supported in this browser");
  }
  await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
}
