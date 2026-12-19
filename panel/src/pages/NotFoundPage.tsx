import { Link } from "react-router";

export function NotFoundPage() {
  return (
    <div className="notice">
      <p>This page does not exist.</p>
      <Link to="/">Go to the start page</Link>
    </div>
  );
}
