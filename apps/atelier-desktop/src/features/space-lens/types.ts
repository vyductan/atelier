export type FileNode = {
  name: string;
  path: string;
  size: number;
  is_dir: boolean;
  children?: FileNode[];
};
