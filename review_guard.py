"""Narrow additional acceptance checks motivated by preserved real model failures."""
import re

def grounding_problems(reply, record):
    if not isinstance(reply, dict):
        return []  # Baseline structure checks report this.
    texts=[reply.get("summary", "")]
    texts += [x.get("statement", "") for x in reply.get("key_findings", []) if isinstance(x,dict)]
    problems=[]
    if not record["context"]["symptoms"]:
        for text in texts:
            if not isinstance(text,str):continue
            for sentence in re.split(r"[.;\n]",text.lower()):
                if re.search(r"\b(no|not|unknown|unavailable|unreported|unspecified|not_assessed)\b",sentence):
                    continue
                if (re.search(r"\breported symptoms?\b",sentence)
                    or re.search(r"\b(cough|shortness of breath|dyspnea|chest pain|dizziness|wheezing|fatigue)\b",sentence)):
                    problems.append("Unsupported symptom assertion with no supplied symptom context: "+sentence.strip())
    audio=record["signals"]["audio"]
    if audio["processing_status"] != "processed":
        for text in texts:
            if isinstance(text,str) and re.search(r"\b(?:no|zero|0) cough(?:s| events)?(?: were| was| are| is)? (?:detected|observed|present)",text,re.I):
                problems.append("Unprocessed audio cannot support a negative cough finding")
    return list(dict.fromkeys(problems))
