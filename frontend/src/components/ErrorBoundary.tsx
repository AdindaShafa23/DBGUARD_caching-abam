import { Component, type ErrorInfo, type ReactNode } from 'react';

interface State { error: Error | null }

/** Keeps one broken page from blanking the whole app; resets when the route changes. */
export default class ErrorBoundary extends Component<{ children: ReactNode; resetKey: string }, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidUpdate(prev: { resetKey: string }) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null });
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('DBGuard page error', error, info.componentStack);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div role="alert" className="card p-6">
        <h2 className="text-base font-semibold">This page failed to render</h2>
        <p className="mt-1 text-sm text-muted">{this.state.error.message}</p>
        <button className="btn-ghost mt-3" onClick={() => this.setState({ error: null })}>Try again</button>
      </div>
    );
  }
}
