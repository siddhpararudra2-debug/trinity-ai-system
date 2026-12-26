import type { Metadata } from 'next';
import ProjectsClient from './ProjectsClient';

export const metadata: Metadata = {
  title: 'Artifacts & Jobs',
  description:
    'Trinity AI artifacts: checksummed STL, GLB, JSON and STEP outputs with job provenance, validation records and SQLite lineage.',
};

export default function ProjectsPage() {
  return <ProjectsClient />;
}
