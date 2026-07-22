import argparse
import json


def count_words(text: str) -> int:
    return len(text.split())


def main() -> None:
    parser = argparse.ArgumentParser(description="Count words in text")
    parser.add_argument("text")
    args = parser.parse_args()
    print(json.dumps({"words": count_words(args.text)}))


if __name__ == "__main__":
    main()
