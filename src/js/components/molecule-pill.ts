import { LitElement, css, html, nothing } from "lit";

// The containing page owns filter selection. A filter pill reports activation
// with molecule-toggle and displays the pressed state supplied by that page.
class MoleculePill extends LitElement {
  static properties = {
    charge: { type: Number },
    count: { type: Number },
    commonName: { attribute: "common-name" },
    mode: { type: String },
    pressed: { type: Boolean },
    open: { state: true },
    floating: { type: Boolean },
  };

  declare charge: number;
  declare count: number;
  declare commonName: string;
  declare mode: "label" | "static" | "filter";
  declare pressed: boolean;
  declare floating: boolean;
  declare private open: boolean;
  private pinned = false;

  constructor() {
    super();
    this.charge = 0;
    this.count = 1;
    this.commonName = "";
    this.mode = "label";
    this.floating = false;
    this.pressed = false;
    this.open = false;
  }

  static styles = css`
    :host {
      position: relative;
      display: inline-flex;
      align-items: baseline;
    }
    .pill {
      --base: #f3f4f6;
      --hover: #e5e7eb;
      --pressed: #d1d5db;
      background: var(--base);
      color: #111827;
      cursor: inherit;
      border: 0;
      border-radius: 999px;
      padding: 1px 0.25rem;
      font: inherit;
      line-height: 1.25;
      white-space: nowrap;
    }
    .positive {
      --base: #ecfdf5;
      --hover: #d1fae5;
      --pressed: #a7f3d0;
      color: #022c22;
    }
    .negative {
      --base: #fff1f2;
      --hover: #ffe4e6;
      --pressed: #fecdd3;
      color: #4c0519;
    }
    .positive.strong {
      --base: #d9fbeb;
      --hover: #a3f5cb;
      --pressed: #4fe7a1;
    }
    .negative.strong {
      --base: #ffe3e5;
      --hover: #ffc9cd;
      --pressed: #fd9ba7;
    }
    button.pill {
      cursor: help;
    }
    button[aria-pressed] {
      cursor: pointer;
    }
    .pill:hover,
    .pill:focus-visible {
      background: var(--hover);
    }
    .pill[aria-pressed="true"] {
      background: var(--pressed);
    }
    @media (min-width: 40rem) {
      .pill {
        border-radius: 0.375rem;
      }
    }
    sub {
      position: relative;
      bottom: -0.25rem;
      font-size: 0.75rem;
      line-height: 0;
      color: #374151;
    }
    [role="tooltip"] {
      position: absolute;
      z-index: 20;
      left: 50%;
      top: 100%;
      transform: translateX(-50%);
      width: max-content;
      max-width: min(18rem, calc(100vw - 2rem));
      box-sizing: border-box;
      border: 1px solid #d1d5db;
      background: white;
      color: #111827;
      border-radius: 0.375rem;
      padding: 0.5rem 0.75rem;
      font-size: 0.875rem;
      font-weight: normal;
      line-height: 1.375;
      text-align: left;
      box-shadow: 0 4px 12px #0002;
    }
    [role="tooltip"][popover] {
      position: fixed;
      inset: auto;
      margin: 0;
      transform: none;
      white-space: normal;
      overflow-wrap: anywhere;
      pointer-events: none;
    }
  `;

  private close = () => {
    this.pinned = false;
    this.open = false;
  };

  private outside = (event: Event) => {
    if (!event.composedPath().includes(this)) this.close();
  };

  private escape = (event: KeyboardEvent) => {
    if (event.key === "Escape") this.close();
  };

  private show() {
    if (!this.commonName) return;
    this.open = true;
    window.addEventListener("pointerdown", this.outside, true);
    window.addEventListener("keydown", this.escape);
  }

  private removeListeners() {
    window.removeEventListener("pointerdown", this.outside, true);
    window.removeEventListener("keydown", this.escape);
    window.removeEventListener("scroll", this.positionTooltip, true);
    window.removeEventListener("resize", this.positionTooltip);
  }

  // A top-layer tooltip stays horizontal even in rotated spectrum labels.
  private positionTooltip = () => {
    const tip = this.renderRoot.querySelector<HTMLElement>("[popover]");
    if (!tip?.matches(":popover-open")) return;
    const rect = this.getBoundingClientRect();
    const { width, height } = tip.getBoundingClientRect();
    const left = rect.left + (rect.width - width) / 2;
    const top =
      rect.bottom + 4 + height <= innerHeight
        ? rect.bottom + 4
        : rect.top - height - 4;
    tip.style.left = Math.max(4, Math.min(left, innerWidth - width - 4)) + "px";
    tip.style.top = Math.max(4, top) + "px";
  };

  protected updated() {
    if (!this.open) this.removeListeners();
    const tip = this.renderRoot.querySelector<HTMLElement>("[popover]");
    if (!tip || !this.isConnected) return;
    tip.togglePopover(this.open);
    if (!this.open) return;
    this.positionTooltip();
    window.addEventListener("scroll", this.positionTooltip, true);
    window.addEventListener("resize", this.positionTooltip);
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    this.close();
    this.removeListeners();
  }

  private enter(event: PointerEvent) {
    if (event.pointerType === "mouse") this.show();
  }

  private leave() {
    if (!this.pinned) this.close();
  }

  private activate() {
    if (this.mode === "filter") {
      this.dispatchEvent(
        new CustomEvent("molecule-toggle", { bubbles: true, composed: true }),
      );
    } else {
      this.pinned = true;
      this.show();
    }
  }

  render() {
    const color =
      this.charge > 0 ? "positive" : this.charge < 0 ? "negative" : "neutral";
    const filter = this.mode === "filter";
    const displayedCount = filter ? 1 : Math.max(1, this.count);
    const strong = Math.abs(this.charge) * displayedCount >= 2 ? "strong" : "";
    const interactive = filter || (this.mode === "label" && this.commonName);
    const pill = interactive
      ? html` <button
          type="button"
          class="pill ${color} ${strong}"
          aria-pressed=${filter ? String(this.pressed) : nothing}
          aria-describedby=${this.commonName ? "name" : nothing}
          @pointerenter=${this.enter}
          @pointerleave=${this.leave}
          @focus=${this.show}
          @blur=${this.close}
          @click=${this.activate}
        >
          <slot></slot>
        </button>`
      : html` <span
          class="pill ${color} ${strong}"
          title=${this.commonName || nothing}
          ><slot></slot
        ></span>`;
    return html`
      ${pill}
      ${!filter && this.count > 1 ? html`<sub>${this.count}</sub>` : nothing}
      ${
        interactive && this.commonName
          ? html` <span
              id="name"
              role="tooltip"
              popover=${this.floating ? "manual" : nothing}
              ?hidden=${!this.open}
              >${this.commonName}</span
            >`
          : nothing
      }
    `;
  }
}

customElements.define("molecule-pill", MoleculePill);
