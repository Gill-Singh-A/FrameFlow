import { LoaderCircle, Play, RotateCcw } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";
import { ApiError } from "../../api/client";
import { Button } from "../../components/Button";
import { type PlayTarget, rememberToken, startSession } from "./playback";

export function PlayButton({
  target,
  label,
  resume = false,
  compact = false,
  caption,
}: {
  target: PlayTarget;
  label: string;
  resume?: boolean;
  compact?: boolean;
  /** Shown after Play or Resume, such as the episode it starts. */
  caption?: string;
}) {
  const navigate = useNavigate();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const play = async () => {
    setPending(true);
    setError(null);
    try {
      const session = await startSession(target);
      rememberToken(session.id, session.token);
      await navigate(`/watch/${session.id}`, { state: { token: session.token } });
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : "Playback could not start.");
      setPending(false);
    }
  };

  const Icon = pending ? LoaderCircle : resume ? RotateCcw : Play;
  return (
    <span className="inline-flex flex-col gap-1">
      <Button
        variant="primary"
        aria-label={label}
        disabled={pending}
        onClick={() => void play()}
        className={compact ? "!px-3 !py-1.5" : ""}
      >
        <Icon
          aria-hidden
          className={`size-4 ${pending ? "animate-spin" : resume ? "" : "fill-current"}`}
        />
        {!compact && (resume ? "Resume" : "Play")}
        {!compact && caption && <span className="font-normal opacity-80">{caption}</span>}
      </Button>
      {error && (
        <span role="alert" className="max-w-xs text-xs text-danger">
          {error}
        </span>
      )}
    </span>
  );
}
