---
license: apache-2.0
base_model: Qwen/Qwen2.5-1.5B-Instruct
language: en
pipeline_tag: text-generation
tags:
  - gguf
  - lora
  - information-extraction
  - job-postings
---

# JobLens skill extractor (1.5B, 4-bit)

A small model that reads a job posting and lists the technical skills it asks
for, as JSON. It is a fine-tuned version of
[Qwen2.5-1.5B-Instruct](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct),
made for [JobLens](https://github.com/rpss30/JobLens-AI). It is small enough to
run without a graphics card.

## Results

Scored on 50 postings whose skills were checked by hand. None of them were used
for training. Recall is the share of the right skills it found, precision is the
share of its answers that were right, and F1 combines the two. Each is worked
out per posting and then averaged.

| | Recall | Precision | F1 |
| --- | ---: | ---: | ---: |
| Base model, before training | 37.7% | 60.0% | 40.6% |
| This model, 16-bit | 63.0% | 85.6% | 69.9% |
| **This model, 4-bit** | 62.4% | 83.5% | **68.7%** |
| JobLens skill dictionary alone | 56.8% | 93.0% | 68.6% |
| **This model as JobLens uses it** | 72.3% | 88.1% | **78.3%** |
| The teacher, `gpt-oss-120b` | 89.5% | 90.9% | 88.6% |

"As JobLens uses it" means dropping any skill the posting never names, then
adding the skills a fixed dictionary finds. On the 23 test postings from
companies that are not in the training data, that scores 77.0%.

By itself, this model is about level with the dictionary. They find different
skills, so the two together do better than either one.

## How to use it

Run it with [llama.cpp](https://github.com/ggml-org/llama.cpp):

```bash
llama-server --model joblens-skill-extractor-1.5b-q4.gguf --ctx-size 8192 --port 8080
```

It was trained on one exact instruction, so use the same one. The posting's
title comes first, then a blank line, then the description:

```bash
curl http://127.0.0.1:8080/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "temperature": 0,
    "max_tokens": 400,
    "messages": [
      {"role": "system", "content": "List the technical skills this job posting asks for. Reply with JSON only, like {\"skills\": [\"python\", \"sql\"]}."},
      {"role": "user", "content": "Backend Engineer\n\nYou will build services in Python and Go, store data in PostgreSQL, and deploy with Docker and Kubernetes."}
    ]
  }'
```

The answer's content is:

```json
{"skills": ["python", "Go", "postgresql", "docker", "kubernetes"]}
```

## Training

- **Method:** LoRA (rank 16, alpha 32, dropout 0.05), merged into the base model
  and then reduced to 4-bit (`Q4_K_M`).
- **Labels:** written by a larger model, `gpt-oss-120b`, running on Groq. This is
  called distillation: the small model learns to copy the big one. One of the
  194 training labels has no record of which model wrote it.
- **Data:** 194 postings from 136 companies to train on, and 22 postings from 13
  other companies to decide when to stop.
- **Settings:** 5 passes, learning rate 1e-4, batches of 4, about 20 minutes on a
  free Tesla T4.

| Pass | Training loss | Validation loss |
| ---: | ---: | ---: |
| 1 | 0.535 | 0.306 |
| **2 (kept)** | 0.311 | **0.266** |
| 3 | 0.177 | 0.285 |
| 4 | 0.108 | 0.312 |
| 5 | 0.064 | 0.320 |

After pass 2 the training loss kept falling while the validation loss rose. The
model had started to memorise its postings, so pass 2 was kept.

An earlier version trained on 122 postings had the same F1 on the test postings
(70.9%, against 70.7% for this one before it was converted). The extra postings
made it more careful, not better overall.

## Limits

- **It misses skills.** It finds about 62% of them, most often missing broad ones
  such as CI/CD, machine learning and APIs.
- **It sometimes invents skills.** For two test postings it listed Python and SQL
  though neither was mentioned. Those are the two skills in the instruction's
  example, so it was probably copying them. Check its answers against the
  posting.
- **It has mostly seen software jobs.** 154 of the 194 training postings, and 44
  of the 50 test postings, are Software Engineering. Its score on other roles is
  not well measured.
- **It copies its teacher's mistakes.** Apart from the test postings, the labels
  were not checked by hand.
- **The test is small.** With 50 postings, a difference of a few points between
  two models may be chance.
- **The test may favour the teacher and the dictionary.** One person checked the
  answers, starting from the skills those two had suggested. A skill only this
  model found may be marked wrong because nobody was asked about it.
- **English postings only,** cut to their first 12,000 characters.

Do not use it to judge or reject job applicants. It reads postings, not people,
and it was never tested for that.
