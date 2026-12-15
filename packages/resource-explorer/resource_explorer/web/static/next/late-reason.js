/** "add a reason": a choice is saved in one press, and its reason can be given after it, or never.
 *
 *  It is written to the decision that press recorded, by its id, so it lands there whatever has been chosen or opened
 *  since. The choice stays saved when this is cancelled or fails. */
import { addDecisionReason } from '/static/re-api.js';
import { inPagePrompt } from '/static/next/confirm-dialog.js';

/** Ask, and save what is typed. Answers the reason; '' when cancelled or left blank. Throws with words when it is
 *  refused. */
export async function askLateReason({ decisionId, what, disposition }) {
  const typed = (await inPagePrompt({
    title: 'Add a reason',
    message: `${what} is already marked ${disposition || 'undecided'}. This adds why.`,
    label: 'Reason (optional)',
    confirmLabel: 'Add',
  }) || '').trim();
  if (!typed) return '';
  try {
    await addDecisionReason(decisionId, typed);
  } catch (err) {
    throw new Error(`the choice is saved; the reason was not added: ${err.message}`);
  }
  return typed;
}
