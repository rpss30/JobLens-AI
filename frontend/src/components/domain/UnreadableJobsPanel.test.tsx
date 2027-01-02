import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { UnreadableJobsPanel } from "@/components/domain/UnreadableJobsPanel";
import type { UnreadableJob } from "@/lib/api/types";

function makeJobs(count: number): UnreadableJob[] {
  return Array.from({ length: count }, (_, index) => ({
    job_id: `job-${index}`,
    title: `Engineer ${index}`,
    company: "Northwind",
    company_domain: "",
    location: "Toronto, ON",
    role_category: "Software Engineering",
    date_posted: "2026-07-01",
    source_url: `https://example.com/jobs/${index}`,
  }));
}

describe("UnreadableJobsPanel", () => {
  it("shows nothing when every posting could be read", () => {
    const { container } = render(<UnreadableJobsPanel jobs={[]} />);

    expect(container).toBeEmptyDOMElement();
  });

  it("links each posting to its own page", () => {
    render(<UnreadableJobsPanel jobs={makeJobs(1)} />);

    expect(screen.getByRole("link", { name: /Engineer 0/ })).toHaveAttribute(
      "href",
      "https://example.com/jobs/0",
    );
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("keeps a long list short until asked for the rest", async () => {
    render(<UnreadableJobsPanel jobs={makeJobs(9)} />);

    expect(screen.getAllByRole("link")).toHaveLength(6);

    await userEvent.click(screen.getByRole("button", { name: "Show all 9" }));

    expect(screen.getAllByRole("link")).toHaveLength(9);
  });
});
