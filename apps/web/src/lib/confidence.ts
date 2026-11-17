import type { RotationPlan } from "@croppilot/contracts";

/**
 * The recommender ends every computed plan explanation with one fixed sentence:
 *   "<Low|Medium|High> confidence (<reason>; <reason>; …): a qualitative grade of the evidence,
 *    not a probability of success."
 * (services/engine/fieldshift/recommender/explanations.py, `_common_tail`; guarded by
 * `test_explanations_end_with_the_confidence_sentence_the_interface_reads`). Reasons that make
 * the grade low are listed before the others, so the first reason always explains the level.
 */
const SENTENCE =
  /(Low|Medium|High) confidence(?: \((.+?)\))?: a qualitative grade of the evidence, not a probability of success\.\s*$/;

const capitalise = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/**
 * The engine's own reasons for a plan's confidence grade, in the engine's order.
 * Returns an empty list when the explanation carries no such sentence (for example demo
 * results) or when its grade does not match `plan.confidence`; nothing is guessed.
 */
export function confidenceReasons(plan: Pick<RotationPlan, "confidence" | "explanation">): string[] {
  const match = SENTENCE.exec(plan.explanation);
  if (!match || match[1].toLowerCase() !== plan.confidence || !match[2]) return [];
  return match[2]
    .split("; ")
    .map((reason) => reason.trim())
    .filter(Boolean)
    .map(capitalise);
}
