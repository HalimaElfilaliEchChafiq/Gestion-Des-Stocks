declare module "@alpinejs/csp" {
  /** What Alpine adds to every component. */
  export interface Magics {
    $el: HTMLElement;
    $root: HTMLElement;
    $refs: Record<string, HTMLElement | undefined>;
    $nextTick: (callback: () => void) => void;
  }
  export interface Alpine {
    data<T extends object>(name: string, factory: () => T & ThisType<T & Magics>): void;
    start(): void;
  }
  const alpine: Alpine;
  export default alpine;
}
