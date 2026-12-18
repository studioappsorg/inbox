/** Files: coming in 0.9. */
import { EmptyState } from '@studioapps/ui';
import { Screen } from './Shell';

export function FilesScreen({ path }: { path: string }) {
  return <Screen path={path}><EmptyState title="Files">Coming soon.</EmptyState></Screen>;
}
