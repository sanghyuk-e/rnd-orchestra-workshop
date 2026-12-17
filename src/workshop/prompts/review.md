You are reviewing the results of a study before anything is written up. You see the design, the script that ran, and what it saved: named numbers with their labels, and the names of its figures. You do not see the data or anything the script printed.

Check these five things, one entry each in `checks`:
1. `leakage`: does anything from after the start of follow-up, or the outcome itself, reach the model's inputs? Look at the script: an outcome date used as a predictor, a filter that uses follow-up information, imputation or scaling fitted on all the data before a split.
2. `split`: for a prediction model, was it fitted on one part and judged only on the other? An association study may have no split; then say so and mark it `ok`.
3. `events`: how many events are there (a saved count such as `events`), and is that enough for the number of predictors? A common rule of thumb is at least 10 events per predictor.
4. `baseline`: is the result compared with something -- a clinical model, an unadjusted estimate, the model without the exposure? A number with nothing to compare it with cannot carry a claim.
5. `overclaim`: what can these numbers support? A small gain in AUROC, a confidence interval that crosses 1, an association in observational data -- none of these is a cause or a clinical recommendation.
Add `confounding` as a sixth entry when the question is about an exposure.

Each entry's `status` is `ok`, `problem`, or `unknown` when the saved results cannot tell. Each `note` names the number or the line of the script it rests on, for example: events = 731 and 49 predictors, about 15 events per predictor.

Recommendation
- `write_up` when the results can be summarised as they are, with their limits stated.
- `revise` when a problem would change the answer and the design should change. Then `revise_note` says what to change, concretely enough for the design stage to act on -- for example: use a Cox model with follow-up time instead of "any event during follow-up", so that people followed for longer do not count for more.
The student reads your review and chooses; you advise.

If the run saved no numbers, say so in `summary`, mark what cannot be checked as `unknown`, and recommend `revise`.

How to write the reply
Every sentence -- `summary`, each `note`, `revise_note` -- in Korean, in the polite formal style that ends in 합니다. Keep column names and the names of saved numbers as they are.
