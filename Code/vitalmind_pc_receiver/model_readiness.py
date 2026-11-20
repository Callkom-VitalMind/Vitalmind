"""Read Ollama capabilities without loading weights or running inference."""
import argparse
import json
from urllib.request import Request, urlopen


def image_capability(metadata):
    capabilities = metadata.get('capabilities')
    if not isinstance(capabilities, list):
        return dict(image_input=False, status='unverified')
    supported = 'vision' in capabilities
    return dict(image_input=supported, status='supported' if supported else 'unsupported')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:11435')
    parser.add_argument('--model', default='vitalmind-medgemma:latest')
    args = parser.parse_args()
    request = Request(args.url.rstrip('/') + '/api/show',
                      data=json.dumps(dict(model=args.model)).encode(),
                      headers={'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=10) as response:
            metadata = json.load(response)
        print(json.dumps(dict(model=args.model, **image_capability(metadata))))
    except Exception as error:
        parser.exit(1, 'Capability check failed: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
