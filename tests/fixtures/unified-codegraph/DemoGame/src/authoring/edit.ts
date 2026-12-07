import { commitCopy, PackWorkingCopy } from './working-copy';
export function changeDefinition(copy: PackWorkingCopy, path: string, text: string) { return commitCopy(copy, path, text); }
