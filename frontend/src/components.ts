import type { Alpine } from "@alpinejs/csp";
import htmx from "htmx.org";

const TOAST_MS = 5000;

interface Toast {
  id: number;
  text: string;
  kind: string;
}

function isTyping(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && target.matches("input, textarea, select");
}

export function components(alpine: Alpine): void {
  /** Navigation on small screens, the palette and the assistant. */
  alpine.data("shell", () => ({
    menuOpen: false,
    assistantOpen: false,
    opener: null as HTMLElement | null,

    get assistantState() {
      return String(this.assistantOpen);
    },
    toggleMenu() {
      this.menuOpen = !this.menuOpen;
    },
    closeMenu() {
      this.menuOpen = false;
    },
    openPalette() {
      const dialog = document.querySelector<HTMLDialogElement>("#palette");
      const input = document.querySelector<HTMLInputElement>("#palette-input");
      if (!dialog || !input || dialog.open) return;
      input.value = "";
      dialog.showModal();
      input.focus();
      htmx.trigger(input, "palette-open");
    },
    openAssistant() {
      this.opener = document.activeElement as HTMLElement;
      this.assistantOpen = true;
      const body = document.querySelector<HTMLElement>("#assistant-body");
      if (body && !body.dataset["loaded"]) {
        body.dataset["loaded"] = "true";
        void htmx.ajax("get", body.dataset["url"] ?? "", { target: body }).then(() => {
          document.querySelector<HTMLElement>("#assistant-question")?.focus();
        });
      } else {
        setTimeout(() => document.querySelector<HTMLElement>("#assistant-question")?.focus(), 60);
      }
    },
    closeAssistant() {
      if (!this.assistantOpen) return;
      this.assistantOpen = false;
      this.opener?.focus();
    },
    keys(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        this.openPalette();
      } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "j") {
        event.preventDefault();
        this.openAssistant();
      } else if (event.key === "/" && !isTyping(event.target)) {
        const search = document.querySelector<HTMLInputElement>("[data-search]");
        if (search) {
          event.preventDefault();
          search.focus();
          search.select();
        }
      }
    },
  }));

  /** Arrow keys and Enter in the command palette. */
  alpine.data("palette", () => ({
    index: 0,
    items() {
      return [...this.$root.querySelectorAll<HTMLAnchorElement>("[role=option]")];
    },
    mark() {
      const items = this.items();
      this.index = Math.min(Math.max(this.index, 0), Math.max(items.length - 1, 0));
      for (const [i, item] of items.entries()) {
        item.setAttribute("aria-selected", String(i === this.index));
        if (i === this.index) {
          item.scrollIntoView({ block: "nearest" });
          this.$refs["input"]?.setAttribute("aria-activedescendant", item.id);
        }
      }
    },
    refresh() {
      this.index = 0;
      this.mark();
    },
    move(event: KeyboardEvent) {
      if (event.key === "ArrowDown") this.index += 1;
      else if (event.key === "ArrowUp") this.index -= 1;
      else if (event.key === "Enter") {
        event.preventDefault();
        this.items()[this.index]?.click();
        return;
      } else return;
      event.preventDefault();
      this.mark();
    },
    dismiss(event: Event) {
      if (event.target === this.$root) (this.$root as HTMLDialogElement).close();
    },
  }));

  alpine.data("dropdown", () => ({
    open: false,
    get expanded() {
      return String(this.open);
    },
    toggle() {
      this.open = !this.open;
    },
    close() {
      this.open = false;
    },
  }));

  /** The dialog that htmx fills with a form. */
  alpine.data("sheet", () => ({
    show() {
      const dialog = this.$root as HTMLDialogElement;
      if (!dialog.open) dialog.showModal();
      dialog.querySelector<HTMLElement>("[autofocus], input:not([type=hidden]), select")?.focus();
    },
    hide() {
      const dialog = this.$root as HTMLDialogElement;
      if (dialog.open) dialog.close();
    },
    dismiss(event: MouseEvent) {
      const target = event.target as HTMLElement;
      if (target === this.$root || target.closest("[data-close]")) this.hide();
    },
  }));

  alpine.data("toasts", () => ({
    list: [] as Toast[],
    init() {
      for (const item of document.querySelectorAll<HTMLElement>("#messages > li")) {
        this.list.push({
          id: Math.random(),
          text: item.textContent.trim(),
          kind: item.dataset["kind"] ?? "success",
        });
      }
      for (const item of this.list) {
        setTimeout(() => (this.list = this.list.filter((t) => t.id !== item.id)), TOAST_MS);
      }
    },
    add(event: CustomEvent<{ text: string; kind: string }>) {
      const item = { id: Math.random(), ...event.detail };
      this.list = [...this.list.slice(-2), item];
      const time = item.kind === "error" ? TOAST_MS * 2 : TOAST_MS;
      setTimeout(() => (this.list = this.list.filter((t) => t.id !== item.id)), time);
    },
  }));

  /** Movement form: a transfer needs a target, a correction needs a reason. */
  alpine.data("movement", () => ({
    kind: "receipt",
    word: "",
    quantity: 0,
    stock: 0,
    place: "",
    filled: false,
    init() {
      this.read();
    },
    read() {
      const kind = this.$root.querySelector<HTMLInputElement>("[name=kind]:checked");
      this.kind = kind?.value ?? "";
      this.word = kind?.closest<HTMLElement>("[data-verb]")?.dataset["verb"] ?? "Record";
      const input = this.$root.querySelector<HTMLInputElement>("[name=quantity]");
      this.filled = input?.value !== "";
      this.quantity = Number(input?.value);
      const field = this.$root.querySelector<HTMLElement>("[name=warehouse]");
      const site = field instanceof HTMLSelectElement ? field.selectedOptions[0] : field;
      this.stock = Number(site?.dataset["level"]);
      this.place = site?.dataset["name"] ?? "";
    },
    /** What the button does, in full: "Receive 20 in Casablanca". */
    get verb() {
      if (this.kind === "count")
        return this.filled ? `Save the count of ${this.quantity}` : "Count";
      if (!this.quantity) return this.word;
      return `${this.word} ${this.quantity.toLocaleString("en-GB")}`;
    },
    get after() {
      if (this.kind === "count") return this.quantity;
      const sign = this.kind === "receipt" || this.kind === "return" ? 1 : -1;
      return this.stock + sign * this.quantity;
    },
    get hasResult() {
      return this.filled && Number.isInteger(this.quantity) && this.place !== "";
    },
    get impossible() {
      return this.after < 0;
    },
    get level() {
      return this.stock.toLocaleString("en-GB");
    },
    get result() {
      return this.impossible ? "not enough" : this.after.toLocaleString("en-GB");
    },
    change(step: number) {
      const input = this.$root.querySelector<HTMLInputElement>("[name=quantity]");
      if (!input) return;
      input.value = String(Math.max((Number(input.value) || 0) + step, 1));
      this.read();
    },
    less() {
      this.change(-1);
    },
    more() {
      this.change(1);
    },
    get isTransfer() {
      return this.kind === "transfer";
    },
    get isCount() {
      return this.kind === "count";
    },
    get quantityLabel() {
      return this.kind === "count" ? "Counted quantity" : "Quantity";
    },
  }));

  /** Ticked lines and their total on the replenishment board. */
  alpine.data("board", () => ({
    count: 0,
    total: "0",
    init() {
      this.sum();
    },
    sum() {
      let total = 0;
      let count = 0;
      for (const row of this.$root.querySelectorAll<HTMLElement>("[data-line]")) {
        const quantity = Number(row.querySelector<HTMLInputElement>("input[type=number]")?.value);
        const amount = quantity * Number(row.dataset["cost"]);
        const cell = row.querySelector<HTMLElement>("[data-amount]");
        if (cell && Number.isFinite(amount)) {
          cell.textContent = amount.toLocaleString("en-GB", { maximumFractionDigits: 0 });
        }
        if (row.querySelector<HTMLInputElement>("input[type=checkbox]")?.checked) {
          count += 1;
          total += amount;
        }
      }
      this.count = count;
      this.total = total.toLocaleString("en-GB", { maximumFractionDigits: 0 });
    },
    all(event: Event) {
      const box = event.target as HTMLInputElement;
      const group = box.closest("[data-group]");
      const lines = group?.querySelectorAll<HTMLInputElement>("[data-line] input[type=checkbox]");
      for (const line of lines ?? []) line.checked = box.checked;
      this.sum();
    },
    get some() {
      return this.count > 0;
    },
    get nothing() {
      return this.count === 0;
    },
    get label() {
      if (this.count === 0) return "Tick the products to order";
      return this.count === 1 ? "1 product selected" : `${this.count} products selected`;
    },
  }));

  /** Camera, code reader and the plus and minus buttons of the scan screen. */
  alpine.data("scanner", () => ({
    state: "off",
    message: "",
    stop: null as (() => void) | null,
    get running() {
      return this.state === "on";
    },
    get idle() {
      return this.state !== "on";
    },
    async start() {
      this.message = "";
      this.state = "starting";
      const video = this.$refs["video"] as HTMLVideoElement;
      try {
        const { startScanner } = await import("./scanner");
        this.stop = await startScanner(video, (code) => {
          this.found(code);
        });
        this.state = "on";
      } catch (error) {
        this.state = "off";
        const name = error instanceof DOMException ? error.name : "";
        this.message =
          name === "NotAllowedError"
            ? "The browser blocked the camera. Allow it in the address bar, or type the code."
            : "No camera was found. Type the code or use a hand scanner.";
      }
    },
    end() {
      this.stop?.();
      this.stop = null;
      this.state = "off";
    },
    found(code: string) {
      this.end();
      const input = this.$refs["code"] as HTMLInputElement;
      input.value = code;
      input.form?.requestSubmit();
    },
    destroy() {
      this.stop?.();
    },
  }));

  alpine.data("assistant", () => ({
    ask(event: Event) {
      const text = (event.currentTarget as HTMLElement).dataset["question"] ?? "";
      const input = this.$refs["question"] as HTMLTextAreaElement;
      input.value = text;
      input.form?.requestSubmit();
    },
    send() {
      const input = this.$refs["question"] as HTMLTextAreaElement;
      const text = input.value.trim();
      if (!text) return;
      const pending = this.$refs["pending"];
      if (pending) pending.textContent = text;
      this.$refs["examples"]?.remove();
      setTimeout(() => {
        input.value = "";
        this.$refs["end"]?.scrollIntoView({ block: "end" });
      });
    },
    done() {
      const answers = this.$root.querySelectorAll("[data-answer]");
      answers[answers.length - 1]?.scrollIntoView({ block: "start" });
      this.$refs["question"]?.focus();
    },
    enter(event: KeyboardEvent) {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        (this.$refs["question"] as HTMLTextAreaElement).form?.requestSubmit();
      }
    },
  }));

  /** File field that also takes a file from the desktop. */
  alpine.data("drop", () => ({
    state: "false",
    label: "Choose a file or drop it here",
    over() {
      this.state = "true";
    },
    out() {
      this.state = "false";
    },
    drop(event: DragEvent) {
      this.out();
      const files = event.dataTransfer?.files;
      if (!files?.length) return;
      (this.$refs["file"] as HTMLInputElement).files = files;
      this.show();
    },
    show() {
      const file = (this.$refs["file"] as HTMLInputElement).files?.[0];
      this.label = file?.name ?? "Choose a file or drop it here";
    },
  }));

  alpine.data("copy", () => ({
    label: "Copy",
    async run() {
      await navigator.clipboard.writeText(this.$refs["text"]?.textContent.trim() ?? "");
      this.label = "Copied";
    },
  }));

  alpine.data("printer", () => ({
    run() {
      window.print();
    },
  }));
}
