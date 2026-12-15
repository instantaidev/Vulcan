// Form-level message. Danger and info banners are announced (role alert / status).
export default function Banner({ variant = "danger", children, ...rest }) {
  if (!children) return null;
  return (
    <div className={`banner banner--${variant}`} role={variant === "danger" ? "alert" : "status"} {...rest}>
      {children}
    </div>
  );
}
