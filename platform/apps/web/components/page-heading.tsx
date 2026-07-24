export function PageHeading({eyebrow, title, subtitle, actions}: {eyebrow: string; title: string; subtitle: string; actions?: React.ReactNode}) {
  return <div className="page-heading"><div><div className="eyebrow">{eyebrow}</div><h1>{title}</h1><p className="subtitle">{subtitle}</p></div>{actions && <div className="toolbar">{actions}</div>}</div>;
}
