# Custom GPT package: how the scores moved

The 32 original cases were used to improve the package, so the first score is a development score.

The first run on `openai/gpt-oss-120b` scored 25 of 32 ([record](proof/gpt_eval_first_run.txt)). Five of those misses were mistakes in my checks (typographic apostrophes and non-breaking spaces, a pattern that matched "cannot guarantee") and two were real, where the assistant refused to write a draft when one detail was missing.

I changed the instructions and the checks, added 8 cases, and a rerun on the same model scored 32 of 40 with 3 cases lost to a rate limit ([record](proof/gpt_eval_second_run_120b.txt)). That model's daily token allowance then ran out, so the final run is on a different model (`qwen/qwen3.8-27b`, 36 of 40, [record](proof/gpt_eval.txt)).

Treat the 29 of 32 as a development score and the 8 added cases as the closer to a fresh test, which I had looked at once before correcting the checks.
