# Models

No model is needed to run StockPilot: the default forecast and the default assistant use the
processor and need no download. Everything below is optional except the first rows.

| Role | Model | Source and revision | License | Size | Video memory at peak |
|---|---|---|---|---|---|
| Forecast, default | Mean of AutoETS, a weekday average and LightGBM | [statsforecast](https://github.com/Nixtla/statsforecast), [LightGBM](https://github.com/microsoft/LightGBM), versions in `uv.lock` | Apache-2.0, MIT | trained every night | none |
| Forecast, optional | [Chronos-2](https://huggingface.co/amazon/chronos-2) | `amazon/chronos-2` at `915ec4364a8c` | Apache-2.0 | 456 MB | 0.8 GB |
| Forecast, compared only | [TimesFM 2.5](https://huggingface.co/google/timesfm-2.5-200m-pytorch) | `google/timesfm-2.5-200m-pytorch` at `1d952420fba8` | Apache-2.0 | 883 MB | 2.4 GB |
| Assistant, default | Matcher with fixed phrases | this repository | MIT | none | none |
| Assistant, optional | [Gemma 4 E4B](https://ollama.com/library/gemma4) | Ollama `gemma4:e4b`, digest `dc35e8d9c606`, Q4_K_M | Apache-2.0 | 6.6 GB | 5.4 GB |
| Assistant, compared only | [Qwen3.5 4B](https://ollama.com/library/qwen3.5) | Ollama `qwen3.5:4b`, digest `d8b0f5e9760c`, Q4_K_M | Apache-2.0 | 3.3 GB | 4.7 GB |
| Assistant, compared only | [Qwen3.5 9B](https://ollama.com/library/qwen3.5) | Ollama `qwen3.5:9b`, digest `56671c2ab938`, Q4_K_M | Apache-2.0 | 6.6 GB | 7.2 GB |

Licenses and revisions were checked on 28 December 2026. Video memory includes about 1.3 GB used by
the desktop for the three language models.

## Run the optional models faster

Everything works on a processor. On a computer with an NVIDIA graphics card, one more file switches on
Chronos-2 and the language model:

```sh
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up --build
```

It needs a recent driver, 8 GB of video memory and about 18 GB of disk space. On Linux, install the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).
The first forecasts come from the default models; click **Compute again** on the Analysis page to use
Chronos-2.

## Which model answers questions

Each model answered 70 questions about the demo company: 40 usual ones, and 30 harder ones with
spelling mistakes, two conditions, requests to change data and questions without an answer. An answer
counts as correct when the function, its arguments and every number are right.

The rule was written before the runs: most correct answers win, and when the confidence intervals
overlap, the lower 95th percentile of the time wins.

| Model | Usual, of 40 | Harder, of 30 | Together | Median time, usual | 95 % answered within |
|---|---|---|---|---|---|
| **Gemma 4 E4B** | 39 | 28 | 96 % | 1.2 s | **3.0 s** |
| Qwen3.5 4B | 40 | 28 | 97 % | 3.0 s | 6.8 s |
| Qwen3.5 9B | 39 | 29 | 97 % | 3.9 s | 11.3 s |
| Matcher, no model | 22 | 10 | 46 % | under 0.1 s | 0.2 s |

The three language models cannot be separated by quality on 70 questions, so the fastest one is the
default. The matcher knows the example questions of the panel and little more.

Two limits of this test: the harder questions were read while the functions were being improved, so
they are not fully unseen, and all questions are in English.

    uv run python -m evaluation.assistant final gemma4:e4b matcher
    uv run python -m evaluation.assistant hard gemma4:e4b matcher

## Which model forecasts demand

See [ADR 0004](adr/0004-forecasting-model.md) for the rule and [PERFORMANCE.md](PERFORMANCE.md) for
all results.

Chronos-2 and TimesFM were trained in advance by Amazon and Google on large collections of time
series. Their authors do not list the public sales data used here, but it is from 2011 and may be in a
collection. The models without pretraining cannot have this advantage, so their results are always
shown next to it.
