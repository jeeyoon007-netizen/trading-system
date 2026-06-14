export function LoadingState() {
  return (
    <main className="state-shell" aria-busy="true">
      <section className="state-card">
        <p className="eyebrow">StockPulse / Loading</p>
        <h1>운영 상태를 불러오는 중입니다</h1>
        <div className="skeleton" />
        <div className="skeleton" style={{ width: "72%" }} />
        <div className="skeleton" style={{ width: "48%" }} />
      </section>
    </main>
  );
}

export function DataErrorState({ message }: { message: string }) {
  return (
    <main className="state-shell">
      <section className="state-card" role="alert">
        <p className="eyebrow">StockPulse / Read Error</p>
        <h1>운영 데이터를 읽지 못했습니다</h1>
        <p>{message}</p>
        <p>
          이 화면은 데이터를 변경하지 않습니다. 서버 환경 변수와 Supabase
          Dashboard 역할 JWT 및 view 권한을 확인하십시오.
        </p>
      </section>
    </main>
  );
}

export function EmptyState({ message }: { message: string }) {
  return <div className="empty">{message}</div>;
}
