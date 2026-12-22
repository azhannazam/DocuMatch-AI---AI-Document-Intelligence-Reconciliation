import type { ScoreBreakdown } from "../api/types";
import { formatScore } from "../lib/format";
import { scoreParts } from "../lib/reviewLabels";
import { ProgressBar } from "./ProgressBar";

/** How the score of a match came about: points per part, out of 100. */
export function ScoreDetails({ score }: { score: ScoreBreakdown }) {
  return (
    <div className="min-w-0">
      <h4 className="mb-1 text-sm font-semibold text-muted">
        Score {formatScore(score.total)} of 100
      </h4>
      <dl className="flex flex-col gap-1">
        {scoreParts
          .filter((part) => part.key !== "receipt" || score.receipt > 0)
          .map((part) => (
            <div
              key={part.key}
              className="grid grid-cols-[minmax(0,1fr)_minmax(3rem,8rem)_4.5rem] items-center gap-2"
            >
              <dt>{part.text}</dt>
              <dd className="contents">
                <ProgressBar
                  label={`${part.text}: ${formatScore(score[part.key])} of ${part.max} points`}
                  value={Math.min(1, score[part.key] / part.max)}
                  className="w-full"
                />
                <span className="text-right text-sm text-muted tabular-nums">
                  {formatScore(score[part.key])} / {part.max}
                </span>
              </dd>
            </div>
          ))}
      </dl>
    </div>
  );
}
