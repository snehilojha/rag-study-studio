import ReactMarkdown from 'react-markdown';

/**
 * Shows text written by the AI: paragraphs, lists, bold and code.
 * Size and colour come from the element around it. HTML in the text is shown as
 * plain text, and images are dropped so a book can't make the page load a URL.
 */
export function Markdown({ text }: { text: string }) {
  return (
    <div className="md">
      <ReactMarkdown disallowedElements={['img']}>{text}</ReactMarkdown>
    </div>
  );
}
