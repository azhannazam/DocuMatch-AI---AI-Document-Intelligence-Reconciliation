/** Stands in for the browser's EventSource, which jsdom lacks. Tests drive it by hand. */
export class FakeEventSource extends EventTarget {
  static readonly CLOSED = 2;
  static instances: FakeEventSource[] = [];
  /** The connections that nobody has closed. */
  static get active(): FakeEventSource[] {
    return FakeEventSource.instances.filter((source) => source.readyState !== 2);
  }

  readyState = 0;
  readonly url: string;

  constructor(url: string) {
    super();
    this.url = url;
    FakeEventSource.instances.push(this);
  }
  close() {
    this.readyState = 2;
  }
  open() {
    this.readyState = 1;
    this.dispatchEvent(new Event("open"));
  }
  /** `final` is an error response, after which browsers do not reconnect. */
  drop({ final = false } = {}) {
    this.readyState = final ? 2 : 0;
    this.dispatchEvent(new Event("error"));
  }
  change(data: { document_id: number | null; status?: string; progress?: number }) {
    this.dispatchEvent(new MessageEvent("change", { data: JSON.stringify(data) }));
  }
}
