import { Compass } from "lucide-react";
import { LinkButton } from "../../components/Button";
import { EmptyState } from "../../components/States";

export function NotFoundPage() {
  return (
    <div className="pt-24">
      <EmptyState icon={Compass} title="This page doesn't exist">
        <LinkButton to="/">Back to Home</LinkButton>
      </EmptyState>
    </div>
  );
}
