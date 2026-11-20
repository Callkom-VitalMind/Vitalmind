"""Measure corpus word error rate on JSONL reference/hypothesis transcripts.

No clips are recorded, uploaded or used for training. Keys: reference, hypothesis.
Keep subjects/sessions separate when building future training and test sets.
"""
import argparse
import json
import re


def words(text):
    if not isinstance(text, str):
        raise ValueError('Transcripts must be strings')
    return re.findall(r"\w+(?:'\w+)?", text.casefold())


def edit_distance(reference, hypothesis):
    previous = list(range(len(hypothesis) + 1))
    for i, token in enumerate(reference, 1):
        current = [i]
        for j, other in enumerate(hypothesis, 1):
            current.append(min(current[-1] + 1, previous[j] + 1,
                               previous[j - 1] + (token != other)))
        previous = current
    return previous[-1]


def evaluate(rows):
    errors = count = utterances = 0
    for row in rows:
        reference, hypothesis = words(row['reference']), words(row['hypothesis'])
        errors += edit_distance(reference, hypothesis)
        count += len(reference)
        utterances += 1
    return dict(utterances=utterances, reference_words=count, word_errors=errors,
                wer=errors / count if count else None,
                normalization='unicode words, casefold, punctuation excluded')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('transcripts')
    args = parser.parse_args()
    with open(args.transcripts, encoding='utf-8') as stream:
        print(json.dumps(evaluate(json.loads(line) for line in stream if line.strip())))
