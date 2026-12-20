const CDN = "https://cdn.discordapp.com/";

/** The CSP allows images only from the Discord CDN; any other address is skipped. */
export function Avatar({ url, className = "avatar" }: { url: string | null; className?: string }) {
  if (url === null || !url.startsWith(CDN)) return null;
  return (
    <img
      className={className}
      src={url}
      alt=""
      width={32}
      height={32}
      referrerPolicy="no-referrer"
    />
  );
}
