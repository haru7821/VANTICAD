/** 화면 전체가 하얗게 죽는 것만은 막는다. 의료 실무자가 쓰는 도구다. */
import { Component, type ErrorInfo, type ReactNode } from "react";

interface State {
  error: Error | null;
}

export default class ErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("UI 오류", error, info.componentStack);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="modal-back">
        <div className="modal" style={{ width: 460 }}>
          <div className="modal__head">화면 오류가 발생했습니다</div>
          <div className="modal__body">
            <p>
              작업 내용은 서버에 저장되지 않습니다. 새로고침 후 다시 시도해 주세요. 반복되면 아래
              내용을 개발자에게 알려주세요.
            </p>
            <p style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--amber)" }}>
              {String(this.state.error?.message ?? this.state.error)}
            </p>
          </div>
          <div className="modal__foot">
            <button className="btn" onClick={() => location.reload()}>
              새로고침
            </button>
          </div>
        </div>
      </div>
    );
  }
}
