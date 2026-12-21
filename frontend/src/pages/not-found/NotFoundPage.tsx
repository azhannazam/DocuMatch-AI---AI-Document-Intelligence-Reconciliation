import { Link } from "react-router";
import { buttonClass } from "../../components/buttonStyles";
import { PageHeader } from "../../components/Page";

type NotFoundPageProps = { title?: string; message?: string };

export function NotFoundPage({
  title = "Page not found",
  message = "There is nothing at this address. The link may be wrong or out of date.",
}: NotFoundPageProps) {
  return (
    <div className="flex flex-col gap-5">
      <PageHeader title={title} />
      <p>{message}</p>
      <Link to="/batches" className={buttonClass("secondary", "self-start")}>
        Go to batches
      </Link>
    </div>
  );
}
