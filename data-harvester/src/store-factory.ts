import type {
  HarvesterConfig,
  R2Credentials,
  SupabaseCredentials
} from "./config.js";
import type { DatasetSink } from "./dataset-sink.js";
import { LocalDatasetStore } from "./parquet-store.js";
import { R2MirroredDatasetStore } from "./r2-store.js";
import { MirroredStore, SupabaseStore } from "./supabase-store.js";

export function createStore(
  config: HarvesterConfig,
  credentials: SupabaseCredentials | null,
  r2Credentials: R2Credentials | null = null
): DatasetSink {
  const local = new LocalDatasetStore(config);
  const parquetStore = r2Credentials
    ? new R2MirroredDatasetStore(local, config, r2Credentials)
    : local;
  return credentials
    ? new MirroredStore(
      parquetStore,
      new SupabaseStore({ config, credentials })
    )
    : parquetStore;
}
