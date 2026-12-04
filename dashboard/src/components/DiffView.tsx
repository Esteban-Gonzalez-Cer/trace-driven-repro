/** A unified diff, line by line, coloured by kind. Text only: nothing in it is ever run or parsed as markup. */
export function DiffView({ diff }: { diff: string }) {
  const lines = diff.replace(/\n$/, "").split("\n");
  return (
    <pre className="code diff" aria-label="The patch">
      {lines.map((line, i) => {
        const kind = line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff ")
          ? "file"
          : line.startsWith("@@")
            ? "hunk"
            : line.startsWith("+")
              ? "add"
              : line.startsWith("-")
                ? "del"
                : "ctx";
        return (
          <span key={i} className={`diff-${kind}`}>
            {line}
            {"\n"}
          </span>
        );
      })}
    </pre>
  );
}
