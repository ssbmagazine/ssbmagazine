export type Lang = "te" | "en";
export type Theme = "light" | "dark";

export type IssueType = "monthly" | "special";

export type Issue = {
  id: string;
  year: number;
  month: number | null;
  type: IssueType;
  slug: string;
  title: { te: string; en: string };
  pdf: string;
  cover: string;
  pageCount: number | null;
  /**
   * Jacket pages put in front of master page 1 in the web PDF (default 0).
   * Page numbers from the search API and the catalogue are master pages;
   * readerLink() adds this to open the right page.
   */
  pageOffset?: number;
};
