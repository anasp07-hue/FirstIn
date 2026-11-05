/** How each source's id ("hn", "simplify") is shown. Unknown ids are shown as they are. */
const SOURCE_LABEL: Record<string, string> = {
  greenhouse: "Greenhouse",
  lever: "Lever",
  ashby: "Ashby",
  smartrecruiters: "SmartRecruiters",
  workable: "Workable",
  adzuna: "Adzuna",
  jooble: "Jooble",
  muse: "The Muse",
  himalayas: "Himalayas",
  remoteok: "Remote OK",
  simplify: "SimplifyJobs",
  hn: "Hacker News",
  manual: "Added by you",
};

export function sourceLabel(source: string): string {
  return Object.hasOwn(SOURCE_LABEL, source) ? SOURCE_LABEL[source] : source;
}
