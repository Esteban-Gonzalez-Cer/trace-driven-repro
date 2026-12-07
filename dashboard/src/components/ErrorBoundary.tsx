import { Component, type ErrorInfo, type ReactNode } from "react";

interface Props {
  children: ReactNode;
  /** When this changes (the address), a page that failed gets another try. */
  resetKey?: string;
}

interface State {
  failed: boolean;
}

/**
 * Catches a page that throws while drawing, so one bad value shows a short notice in that page's
 * place instead of blanking the whole app: the header and Sign out stay usable. The error itself is
 * not shown (it may quote data from a crashed app); it goes to the browser console.
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { failed: false };

  static getDerivedStateFromError(): State {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("A page could not be shown:", error, info.componentStack);
  }

  componentDidUpdate(previous: Props) {
    if (this.state.failed && previous.resetKey !== this.props.resetKey) this.setState({ failed: false });
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div className="card stack" role="alert">
        <p>This part could not be shown.</p>
        <p>
          <button type="button" className="button small" onClick={() => window.location.reload()}>
            Reload
          </button>
        </p>
      </div>
    );
  }
}
