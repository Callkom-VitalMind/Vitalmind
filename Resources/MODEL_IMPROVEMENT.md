# Next MedGemma experiment

The first target is missing-data handling. In the saved readback test, both variants preserved the numbers in all 100 complete cases and returned the required null in zero of 100 masked cases. The paired results used the same Q8_0 base with LoRA disabled and enabled. The current Jetson serves Q4_K_M. [Saved benchmark](verification/MEDGEMMA_PILOT_20261130.json)

## Deployed dashboard readback

The dashboard now answers direct pulse and SpO₂ questions from the oximeter snapshot captured when the question is sent. A current reading is displayed with its unit. Missing values remain JSON null in the chat API and appear as “unavailable” in the reply and dashboard. The three-second freshness limit is checked against both the synchronized ESP32 receipt timestamp and the receiver's reading age. Disconnects and acquisition errors suppress cached readings.

The existing Control D firmware and packet parser still validate the device packet as a pair. The chat snapshot and display handle each field independently if a validated source supplies only one. Older sensor exchanges are excluded from MedGemma's generation history. MedGemma still handles explanations. A personalized explanation that fails grounding checks twice falls back to the verified readout.

The Jetson passed 33 voice, sensor-context, reply-format, and HTTP tests against both the checked-in and deployed source layouts. Those tests cover complete, partial, missing, stale, and disconnected observations and inject older numeric values into chat history. The running dashboard also returned both fields as unavailable with the oximeter input disconnected. These checks measure application behavior. The original standalone model and LoRA benchmark results are unchanged.

Re-run the software tests from `Deployment/jetson` using the project Python environment.

```bash
python -m unittest test_chat_sensor_context test_chat_reply_format test_voice_chat test_voice_http
```

## Compare two configurations

| Configuration | Change |
| --- | --- |
| Baseline | Run the pre-fix dashboard with Q4_K_M and its original validation and retry behavior. |
| Updated dashboard | Run the deployed readback and explanation paths above with the same Q4_K_M weights. |

Run both on the same inputs with the same quantized weights, prompt budget, and hardware. This measures the behavior of the complete answer pipeline. Include fresh readings, one missing reading, both missing, stale or disconnected readings, and a previous chat turn containing a value that later becomes unavailable. Use the earlier BIDMC and VitalDB cases for regression checks. Reserve new records and chat fixtures for the final comparison, with record-level separation from development cases. The [existing scripts](../Code/medgemma_training/) prepare public cases and evaluate the original model and adapter.

## Score the result

- Report exact values and units for present readings and correct handling of absent readings.
- Count invented readings, stale values presented as current, unsupported claims, and fallbacks.
- Report median and 95th-percentile Jetson response time and how often the response runs out of tokens.
- Use a separate, blinded review to score explanation quality on the same inputs. Keep adapter training as a follow-up only if explanation quality remains weak after the evidence path improves.

To measure the cost of quantization, run an additional paired comparison of the same checkpoint at higher precision and Q4_K_M with identical inputs, decoding settings and inference software. Report results separately for complete readings and missing readings.

For the detectors, evaluate YAMNet on recordings from the actual USB microphone and report missed coughs and false alerts per hour. Complete the fall observer's held-out replay and measure alert delivery to the paired phone separately from model detection time.
