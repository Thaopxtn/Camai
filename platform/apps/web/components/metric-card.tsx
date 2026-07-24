export function MetricCard({label, value, detail, tone}: {label: string; value: string | number; detail: string; tone?: string}) {
  return <div className="metric" style={{"--tone": tone} as React.CSSProperties}><div className="metric-label">{label}</div><div className="metric-value">{value}</div><small>{detail}</small></div>;
}
