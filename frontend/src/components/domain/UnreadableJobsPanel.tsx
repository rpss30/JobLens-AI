"use client";

import { useState } from "react";

import { CompanyLogo } from "@/components/domain/CompanyLogo";
import { Button } from "@/components/ui/Button";
import { Card, CardHeader } from "@/components/ui/Card";
import type { UnreadableJob } from "@/lib/api/types";
import { formatCount, formatDate } from "@/lib/format";

const COLLAPSED_COUNT = 6;

/**
 * Postings that were found but whose description could not be read.
 *
 * No score, badge or skill appears here on purpose: with no description there
 * is nothing to compare a candidate against.
 */
export function UnreadableJobsPanel({ jobs }: { jobs: UnreadableJob[] }) {
  const [isExpanded, setIsExpanded] = useState(false);

  if (jobs.length === 0) {
    return null;
  }

  const shownJobs = isExpanded ? jobs : jobs.slice(0, COLLAPSED_COUNT);

  return (
    <Card>
      <CardHeader
        title="Also worth a look"
        headingLevel="h3"
        description={`We found ${formatCount(jobs.length)} more ${
          jobs.length === 1 ? "job" : "jobs"
        } but couldn't read the full description, so ${
          jobs.length === 1 ? "it isn't" : "they aren't"
        } scored or ranked. Open the posting to see if it fits.`}
      />
      <ul className="grid md:grid-cols-2">
        {shownJobs.map((job) => (
          <li key={job.job_id} className="min-w-0">
            <a
              href={job.source_url}
              target="_blank"
              rel="noreferrer noopener"
              className="flex h-full items-center gap-3 px-5 py-3 transition-colors hover:bg-surface-muted"
            >
              <CompanyLogo name={job.company} domain={job.company_domain} />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-text">
                  {job.title}
                </span>
                <span className="block truncate text-sm text-text-muted">
                  {job.company}
                </span>
                <span className="block truncate text-xs text-text-muted">
                  {[job.location, formatDate(job.date_posted)]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </span>
              <span aria-hidden="true" className="shrink-0 text-text-muted">
                ↗
              </span>
              <span className="sr-only">(opens in a new tab)</span>
            </a>
          </li>
        ))}
      </ul>
      {jobs.length > COLLAPSED_COUNT ? (
        <div className="border-t border-border px-5 py-3">
          <Button
            variant="secondary"
            aria-expanded={isExpanded}
            onClick={() => setIsExpanded(!isExpanded)}
          >
            {isExpanded ? "Show fewer" : `Show all ${formatCount(jobs.length)}`}
          </Button>
        </div>
      ) : null}
    </Card>
  );
}
