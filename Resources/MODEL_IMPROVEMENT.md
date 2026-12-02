# Next MedGemma experiment

The first target is missing-data handling. In the saved readback test, both variants preserved the numbers in all 100 complete cases and returned the required null in zero of 100 masked cases. The paired results used the same Q8_0 base with LoRA disabled and enabled. The current Jetson serves Q4_K_M. [Saved benchmark](verification/MEDGEMMA_PILOT_20261130.json)

## Compare two configurations

| Configuration | Change |
| --- | --- |
| Deployed baseline | Run the current Q4_K_M model with the existing validation and retry behavior. |
| Candidate | Let software populate numeric facts, units, timestamps and missing fields from the validated sensor snapshot. Ask MedGemma for a concise explanation grounded in those facts. If the explanation introduces an unsupported claim, return the verified sensor summary. |

Run both on the same inputs with the same quantized weights, prompt budget, and hardware. This measures the behavior of the complete answer pipeline. Include fresh readings, one missing reading, both missing, stale or disconnected readings, and a previous chat turn containing a value that later becomes unavailable. Use the earlier BIDMC and VitalDB cases for regression checks. Reserve new records and chat fixtures for the final comparison, with record-level separation from development cases. The [existing scripts](../Code/medgemma_training/) prepare public cases and evaluate the original model and adapter.

## Score the result

- Report exact values and units for present readings and correct handling of absent readings.
- Count invented readings, stale values presented as current, unsupported claims, and fallbacks.
- Report median and 95th-percentile Jetson response time and how often the response runs out of tokens.
- Use a separate, blinded review to score explanation quality on the same inputs. Keep adapter training as a follow-up only if explanation quality remains weak after the evidence path improves.

To measure the cost of quantization, run an additional paired comparison of the same checkpoint at higher precision and Q4_K_M with identical inputs, decoding settings and inference software. Report results separately for complete readings and missing readings.

For the detectors, evaluate YAMNet on recordings from the actual USB microphone and report missed coughs and false alerts per hour. Complete the fall observer's held-out replay and measure alert delivery to the paired phone separately from model detection time.
