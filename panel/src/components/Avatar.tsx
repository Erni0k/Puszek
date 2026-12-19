const CDN = "https://cdn.discordapp.com/";

/** The CSP allows images only from the Discord CDN; any other address is skipped. */
export function Avatar({ url }: { url: string }) {
  if (!url.startsWith(CDN)) return null;
  return (
    <img className="avatar" src={url} alt="" width={32} height={32} referrerPolicy="no-referrer" />
  );
}
