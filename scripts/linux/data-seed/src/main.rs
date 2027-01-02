//! Build the macOS APFS Data seed (`data.dbr` payload before DBRDISK1 packing)
//! exclusively on Linux from a decrypted macOS IPSW OS raw APFS image.
//!
//! It reads `/System/Library/Templates/Data` from the OS image, applies the
//! same template-to-seed transformation as UniXNU's make-macos-data-seed.py
//! (keep real files under private/, Users/, Library/Preferences/ and
//! Library/Keychains/; turn all other template files and the four READONLY
//! directories into symlinks to the system template), and writes a sparse
//! APFS container of the requested size with the requested Data volume UUID.

use anyhow::{anyhow, bail, ensure, Context, Result};
use apfs_writer::builder::{verify, Compressed, ContainerBuilder, EntryKind, FileEntry, Source};
use apfs_writer::Image;
use std::collections::{BTreeMap, HashMap};
use std::fs::{File, OpenOptions};
use std::io::Read;
use std::os::unix::fs::FileExt;
use std::path::PathBuf;

const BLOCK_SIZE: usize = 4096;
const NX_MAGIC: u32 = u32::from_le_bytes(*b"NXSB");
const APSB_MAGIC: u32 = u32::from_le_bytes(*b"APSB");

const KEEP: &[&str] = &["private/", "Users/", "Library/Preferences/", "Library/Keychains/"];
const READONLY: &[&str] = &[
    "Library/Apple",
    "Library/Application Support/Apple",
    "Library/Documentation",
    "Library/WebServer",
];
const TEMPLATE_PATH: &str = "System/Library/Templates/Data";
const UF_COMPRESSED: u32 = 0x20;

fn u16at(b: &[u8], off: usize) -> u16 {
    u16::from_le_bytes(b[off..off + 2].try_into().unwrap())
}
fn u32at(b: &[u8], off: usize) -> u32 {
    u32::from_le_bytes(b[off..off + 4].try_into().unwrap())
}
fn u64at(b: &[u8], off: usize) -> u64 {
    u64::from_le_bytes(b[off..off + 8].try_into().unwrap())
}

fn pread_exact(file: &File, off: u64, buf: &mut [u8]) -> Result<()> {
    file.read_exact_at(buf, off)
        .with_context(|| format!("reading {:#x} bytes at offset {:#x}", buf.len(), off))
}
fn read_block(file: &File, bno: u64) -> Result<Vec<u8>> {
    let mut b = vec![0u8; BLOCK_SIZE];
    pread_exact(file, bno * BLOCK_SIZE as u64, &mut b)?;
    Ok(b)
}

#[derive(Clone)]
struct Inode {
    private_id: u64,
    mod_time: u64,
    bsd_flags: u32,
    uid: u32,
    gid: u32,
    mode: u16,
    uncompressed_size: u64,
    dstream_size: u64,
}

#[derive(Clone)]
struct Drec {
    name: String,
    file_id: u64,
}

#[derive(Clone)]
enum XattrData {
    Embedded(Vec<u8>),
    Stream { id: u64, size: u64 },
}

#[derive(Clone)]
struct Xattr {
    flags: u16,
    data: XattrData,
}

#[derive(Clone, Copy)]
struct Extent {
    logical: u64,
    len: u64,
    paddr: u64,
}

struct Catalog {
    inodes: HashMap<u64, Inode>,
    children: HashMap<u64, Vec<Drec>>,
    xattrs: HashMap<u64, BTreeMap<String, Xattr>>,
    extents: HashMap<u64, Vec<Extent>>,
}

impl Catalog {
    fn xattr_value(&self, file: &File, ino: u64, name: &str) -> Result<Option<Vec<u8>>> {
        let Some(x) = self.xattrs.get(&ino).and_then(|m| m.get(name)) else { return Ok(None) };
        match &x.data {
            XattrData::Embedded(d) => Ok(Some(d.clone())),
            XattrData::Stream { id, size } => {
                if x.flags & 0x1 == 0 {
                    bail!("xattr {name} on inode {ino} is a stream without DATA_STREAM flag");
                }
                Ok(Some(self.read_stream(file, *id, *size)?))
            }
        }
    }

    fn read_stream(&self, file: &File, id: u64, size: u64) -> Result<Vec<u8>> {
        if size > 512 * 1024 * 1024 {
            bail!("stream {id} is too large: {size}");
        }
        let mut out = vec![0u8; size as usize];
        let Some(list) = self.extents.get(&id) else { return Ok(out) };
        for ex in list {
            if ex.paddr == 0 || ex.logical >= size || ex.len == 0 {
                continue;
            }
            let n = ex.len.min(size - ex.logical) as usize;
            let dst = &mut out[ex.logical as usize..ex.logical as usize + n];
            pread_exact(file, ex.paddr * BLOCK_SIZE as u64, dst)?;
        }
        Ok(out)
    }

    fn child(&self, parent: u64, name: &str) -> Result<u64> {
        let list = self.children.get(&parent).ok_or_else(|| anyhow!("directory inode {parent} has no children"))?;
        let found: Vec<_> = list.iter().filter(|d| d.name == name).collect();
        ensure!(found.len() == 1, "path component {name:?} under {parent}: found {} matches", found.len());
        Ok(found[0].file_id)
    }
}

fn parse_inode(v: &[u8]) -> Result<Inode> {
    ensure!(v.len() >= 92, "short inode value ({} bytes)", v.len());
    let mut ino = Inode {
        private_id: u64at(v, 8),
        mod_time: u64at(v, 24),
        bsd_flags: u32at(v, 68),
        uid: u32at(v, 72),
        gid: u32at(v, 76),
        mode: u16at(v, 80),
        uncompressed_size: u64at(v, 84),
        dstream_size: 0,
    };
    if v.len() > 96 {
        let count = u16at(v, 92) as usize;
        let mut off = 96 + 4 * count;
        for i in 0..count {
            let ty = v[96 + i * 4];
            let len = u16at(v, 96 + i * 4 + 2) as usize;
            if ty == 8 && off + 8 <= v.len() {
                ino.dstream_size = u64at(v, off);
            }
            off += len.next_multiple_of(8);
        }
    }
    Ok(ino)
}

fn parse_catalog(file: &File, cat_root: u64, hashed: bool, resolve: &dyn Fn(u64) -> Result<u64>) -> Result<Catalog> {
    let mut cat = Catalog {
        inodes: HashMap::new(),
        children: HashMap::new(),
        xattrs: HashMap::new(),
        extents: HashMap::new(),
    };
    walk_btree(file, cat_root, None, resolve, &mut |k, v| {
        ensure!(k.len() >= 8, "short catalog key");
        let hdr = u64at(k, 0);
        let (id, ty) = (hdr & 0x0fff_ffff_ffff_ffff, hdr >> 60);
        match ty {
            3 => {
                let ino = parse_inode(v)?;
                cat.inodes.insert(id, ino);
            }
            4 => {
                ensure!(k.len() >= 10, "short xattr key");
                let name_len = u16at(k, 8) as usize;
                ensure!(name_len >= 1 && 10 + name_len <= k.len(), "bad xattr name length");
                let name = String::from_utf8(k[10..10 + name_len - 1].to_vec())
                    .with_context(|| format!("xattr name on inode {id} is not UTF-8"))?;
                ensure!(v.len() >= 4, "short xattr value");
                let flags = u16at(v, 0);
                let xlen = u16at(v, 2) as usize;
                ensure!(4 + xlen <= v.len(), "short xattr data on inode {id}");
                let data = &v[4..4 + xlen];
                let xd = if flags & 0x1 != 0 {
                    ensure!(data.len() >= 16, "short xattr dstream on inode {id}");
                    XattrData::Stream { id: u64at(data, 0), size: u64at(data, 8) }
                } else {
                    XattrData::Embedded(data.to_vec())
                };
                cat.xattrs.entry(id).or_default().insert(name, Xattr { flags, data: xd });
            }
            8 => {
                ensure!(k.len() >= 16 && v.len() >= 16, "short extent record");
                let logical = u64at(k, 8);
                let len = u64at(v, 0) & 0x00ff_ffff_ffff_ffff;
                let paddr = u64at(v, 8);
                cat.extents.entry(id).or_default().push(Extent { logical, len, paddr });
            }
            9 => {
                let (name_off, name_len) = if hashed {
                    ensure!(k.len() >= 12, "short hashed dentry key");
                    (12usize, (u32at(k, 8) & 0x3ff) as usize)
                } else {
                    ensure!(k.len() >= 10, "short dentry key");
                    (10usize, u16at(k, 8) as usize)
                };
                ensure!(name_len >= 1 && name_off + name_len <= k.len(), "bad dentry name length");
                let name = String::from_utf8(k[name_off..name_off + name_len - 1].to_vec())
                    .with_context(|| format!("dentry name under inode {id} is not UTF-8"))?;
                ensure!(v.len() >= 18, "short dentry value");
                let file_id = u64at(v, 0);
                cat.children.entry(id).or_default().push(Drec { name, file_id });
            }
            _ => {}
        }
        Ok(())
    })?;
    Ok(cat)
}

fn walk_btree(
    file: &File,
    bno: u64,
    fixed: Option<(usize, usize)>,
    resolve: &dyn Fn(u64) -> Result<u64>,
    visit: &mut dyn FnMut(&[u8], &[u8]) -> Result<()>,
) -> Result<()> {
    let b = read_block(file, bno)?;
    let flags = u16at(&b, 0x20);
    let leaf = flags & 0x2 != 0;
    let root = flags & 0x1 != 0;
    let fixed_kv = flags & 0x4 != 0;
    let n = u32at(&b, 0x24) as usize;
    let toc = 0x38 + u16at(&b, 0x28) as usize;
    let key_base = toc + u16at(&b, 0x2a) as usize;
    let val_end = BLOCK_SIZE - if root { 40 } else { 0 };
    if leaf {
        for i in 0..n {
            let (koff, klen, voff, vlen) = if fixed_kv {
                let (ks, vs) = fixed.ok_or_else(|| anyhow!("fixed-kv node without known sizes"))?;
                let e = toc + i * 4;
                (u16at(&b, e) as usize, ks, u16at(&b, e + 2) as usize, vs)
            } else {
                let e = toc + i * 8;
                (u16at(&b, e) as usize, u16at(&b, e + 2) as usize, u16at(&b, e + 4) as usize, u16at(&b, e + 6) as usize)
            };
            let kstart = key_base + koff;
            let vstart = val_end.checked_sub(voff).ok_or_else(|| anyhow!("bad value offset"))?;
            ensure!(kstart + klen <= BLOCK_SIZE && vstart + vlen <= BLOCK_SIZE, "leaf entry out of bounds");
            visit(&b[kstart..kstart + klen], &b[vstart..vstart + vlen])?;
        }
    } else {
        let mut children = Vec::with_capacity(n);
        for i in 0..n {
            let (voff, vlen) = if fixed_kv {
                let e = toc + i * 4;
                (u16at(&b, e + 2) as usize, 8usize)
            } else {
                let e = toc + i * 8;
                (u16at(&b, e + 4) as usize, u16at(&b, e + 6) as usize)
            };
            let vstart = val_end.checked_sub(voff).ok_or_else(|| anyhow!("bad internal value offset"))?;
            ensure!(vlen >= 8 && vstart + vlen <= BLOCK_SIZE, "internal entry out of bounds");
            children.push(u64at(&b, vstart));
        }
        for child in children {
            let paddr = resolve(child)?;
            walk_btree(file, paddr, fixed, resolve, visit)?;
        }
    }
    Ok(())
}

fn read_omap(file: &File, omap_bno: u64, max_xid: u64) -> Result<HashMap<u64, u64>> {
    let om = read_block(file, omap_bno)?;
    let root_bno = u64at(&om, 48);
    let mut best: HashMap<u64, (u64, u64)> = HashMap::new();
    walk_btree(file, root_bno, Some((16, 16)), &|bno| Ok(bno), &mut |k, v| {
        let (oid, xid) = (u64at(k, 0), u64at(k, 8));
        if xid <= max_xid && best.get(&oid).is_none_or(|b| b.0 < xid) {
            best.insert(oid, (xid, u64at(v, 8)));
        }
        Ok(())
    })?;
    Ok(best.into_iter().map(|(oid, (_, paddr))| (oid, paddr)).collect())
}

struct OsImage {
    file: File,
    catalog: Catalog,
}

impl OsImage {
    fn open(path: &PathBuf) -> Result<Self> {
        let file = File::open(path).with_context(|| format!("opening OS image {}", path.display()))?;
        let b0 = read_block(&file, 0)?;
        ensure!(u32at(&b0, 32) == NX_MAGIC, "not an APFS container (NXSB missing)");
        ensure!(u32at(&b0, 36) as usize == BLOCK_SIZE, "unsupported APFS block size");
        let (desc_base, desc_blocks) = (u64at(&b0, 112), u32at(&b0, 104) & 0x7fff_ffff);
        let mut sb = b0;
        for i in 0..desc_blocks as u64 {
            let b = read_block(&file, desc_base + i)?;
            if u32at(&b, 32) == NX_MAGIC && u64at(&b, 16) > u64at(&sb, 16) {
                sb = b;
            }
        }
        let sb_xid = u64at(&sb, 16);
        let cont_omap = read_omap(&file, u64at(&sb, 160), sb_xid)?;
        let vol_oid = u64at(&sb, 184);
        let vol_paddr = *cont_omap.get(&vol_oid).context("volume missing from container omap")?;
        let vol = read_block(&file, vol_paddr)?;
        ensure!(u32at(&vol, 32) == APSB_MAGIC, "bad APSB magic");
        ensure!(u64at(&vol, 0x108) & 0x1 != 0, "encrypted APFS volume is not supported");
        let incompat = u64at(&vol, 0x38);
        let hashed = incompat & 0x9 != 0;
        let vol_omap = read_omap(&file, u64at(&vol, 0x80), u64at(&vol, 16))?;
        let resolve = |oid: u64| vol_omap.get(&oid).copied().ok_or_else(|| anyhow!("oid {oid} missing from volume omap"));
        let cat_root = resolve(u64at(&vol, 0x88))?;
        let catalog = parse_catalog(&file, cat_root, hashed, &resolve)?;
        eprintln!(
            "OS APFS: inodes={} dirs-with-children={} xattr-inodes={} extent-streams={} hashed={}",
            catalog.inodes.len(),
            catalog.children.len(),
            catalog.xattrs.len(),
            catalog.extents.len(),
            hashed
        );
        Ok(OsImage { file, catalog })
    }
}

fn is_readonly_top(path: &str) -> bool {
    READONLY.contains(&path)
}
fn is_readonly_descendant(path: &str) -> bool {
    READONLY.iter().any(|p| path.starts_with(&format!("{p}/")))
}
fn is_kept(path: &str) -> bool {
    KEEP.iter().any(|p| path.starts_with(p))
}
fn hex_encode(data: &[u8]) -> String {
    let mut s = String::with_capacity(data.len() * 2);
    for b in data {
        s.push_str(&format!("{b:02x}"));
    }
    s
}

fn extra_xattrs(img: &OsImage, ino: u64) -> Result<Vec<(String, Vec<u8>)>> {
    let Some(map) = img.catalog.xattrs.get(&ino) else { return Ok(Vec::new()) };
    let mut out = Vec::new();
    for name in map.keys() {
        if name == "com.apple.fs.symlink" || name == "com.apple.decmpfs" || name == "com.apple.ResourceFork" {
            continue;
        }
        let value = img.catalog.xattr_value(&img.file, ino, name)?.unwrap_or_default();
        // macOS ditto dropped empty com.apple.rootless xattrs on the generated seed.
        if name == "com.apple.rootless" && value.is_empty() {
            continue;
        }
        out.push((name.clone(), value));
    }
    Ok(out)
}

fn template_entries(img: &OsImage, template_ino: u64) -> Result<(Vec<FileEntry>, Summary)> {
    let mut entries = Vec::new();
    let mut summary = Summary::default();
    walk_template(img, template_ino, "", &mut entries, &mut summary)?;
    Ok((entries, summary))
}

#[derive(Default)]
struct Summary {
    total: u64,
    dirs: u64,
    files: u64,
    compressed: u64,
    symlinks: u64,
    regular_bytes: u64,
    compressed_rsrc_bytes: u64,
}

fn walk_template(
    img: &OsImage,
    dir_ino: u64,
    prefix: &str,
    out: &mut Vec<FileEntry>,
    sum: &mut Summary,
) -> Result<()> {
    let mut children = img.catalog.children.get(&dir_ino).cloned().unwrap_or_default();
    children.sort_by(|a, b| a.name.as_bytes().cmp(b.name.as_bytes()));
    for d in children {
        let path = if prefix.is_empty() { d.name.clone() } else { format!("{prefix}/{}", d.name) };
        if is_readonly_descendant(&path) {
            continue;
        }
        let inode = img.catalog.inodes.get(&d.file_id).with_context(|| format!("{path}: inode {} missing", d.file_id))?;
        let type_bits = inode.mode & 0o170000;
        let perms = inode.mode & 0o7777;
        if !path.is_ascii() {
            bail!("{path}: non-ASCII path not supported by the Linux APFS writer");
        }
        sum.total += 1;
        if is_readonly_top(&path) {
            ensure!(type_bits == 0o040000, "{path}: READONLY entry is not a directory");
            let target = format!("/{TEMPLATE_PATH}/{path}");
            out.push(FileEntry {
                path: path.clone(),
                kind: EntryKind::Symlink(target),
                mode: 0o700,
                uid: inode.uid,
                gid: inode.gid,
                mtime_ns: inode.mod_time,
                bsd_flags: 0,
                xattrs: Vec::new(),
                size: 0,
            });
            sum.symlinks += 1;
            continue;
        }
        match type_bits {
            0o040000 => {
                let xattrs = extra_xattrs(img, d.file_id)?;
                out.push(FileEntry {
                    path: path.clone(),
                    kind: EntryKind::Dir,
                    mode: perms,
                    uid: inode.uid,
                    gid: inode.gid,
                    mtime_ns: inode.mod_time,
                    bsd_flags: inode.bsd_flags,
                    xattrs,
                    size: 0,
                });
                sum.dirs += 1;
                walk_template(img, d.file_id, &path, out, sum)?;
            }
            0o100000 => {
                if !is_kept(&path) {
                    let target = format!("/{TEMPLATE_PATH}/{path}");
                    out.push(FileEntry {
                        path: path.clone(),
                        kind: EntryKind::Symlink(target),
                        mode: 0o700,
                        uid: inode.uid,
                        gid: inode.gid,
                        mtime_ns: inode.mod_time,
                        bsd_flags: 0,
                        xattrs: Vec::new(),
                        size: 0,
                    });
                    sum.symlinks += 1;
                    continue;
                }
                let xattrs = extra_xattrs(img, d.file_id)?;
                let compressed = inode.bsd_flags & UF_COMPRESSED != 0;
                if compressed {
                    let decmpfs = img.catalog.xattr_value(&img.file, d.file_id, "com.apple.decmpfs")?
                        .ok_or_else(|| anyhow!("{path}: compressed but missing com.apple.decmpfs"))?;
                    ensure!(decmpfs.len() >= 16 && &decmpfs[..4] == b"fpmc", "{path}: malformed decmpfs");
                    let rsrc = img.catalog.xattr_value(&img.file, d.file_id, "com.apple.ResourceFork")?.unwrap_or_default();
                    let size = if inode.uncompressed_size != 0 { inode.uncompressed_size } else { u64at(&decmpfs, 8) };
                    sum.compressed_rsrc_bytes += rsrc.len() as u64;
                    out.push(FileEntry {
                        path: path.clone(),
                        kind: EntryKind::Compressed(Compressed { decmpfs, rsrc }),
                        mode: perms,
                        uid: inode.uid,
                        gid: inode.gid,
                        mtime_ns: inode.mod_time,
                        bsd_flags: inode.bsd_flags,
                        xattrs,
                        size,
                    });
                    sum.files += 1;
                    sum.compressed += 1;
                } else {
                    let data = if inode.dstream_size > 0 {
                        img.catalog.read_stream(&img.file, inode.private_id, inode.dstream_size)?
                    } else {
                        Vec::new()
                    };
                    ensure!(data.len() as u64 == inode.dstream_size, "{path}: short file data");
                    sum.regular_bytes += data.len() as u64;
                    out.push(FileEntry {
                        path: path.clone(),
                        kind: EntryKind::File(Source::Mem(data)),
                        mode: perms,
                        uid: inode.uid,
                        gid: inode.gid,
                        mtime_ns: inode.mod_time,
                        bsd_flags: inode.bsd_flags,
                        xattrs,
                        size: inode.dstream_size,
                    });
                    sum.files += 1;
                }
            }
            0o120000 => {
                let target = img.catalog.xattr_value(&img.file, d.file_id, "com.apple.fs.symlink")?
                    .ok_or_else(|| anyhow!("{path}: symlink without com.apple.fs.symlink"))?;
                let target = target.strip_suffix(&[0]).unwrap_or(&target);
                let target = String::from_utf8(target.to_vec()).with_context(|| format!("{path}: link target not UTF-8"))?;
                // macOS ditto copies template symlinks as fresh symlinks (mode/owner/target
                // preserved, flags and extra xattrs dropped).
                out.push(FileEntry {
                    path: path.clone(),
                    kind: EntryKind::Symlink(target),
                    mode: perms,
                    uid: inode.uid,
                    gid: inode.gid,
                    mtime_ns: inode.mod_time,
                    bsd_flags: 0,
                    xattrs: Vec::new(),
                    size: 0,
                });
                sum.symlinks += 1;
            }
            _ => bail!("{path}: unsupported file type {:o}", inode.mode),
        }
    }
    Ok(())
}

fn parse_uuid(s: &str) -> Result<[u8; 16]> {
    let hex: String = s.chars().filter(|c| *c != '-').collect();
    ensure!(hex.len() == 32 && hex.chars().all(|c| c.is_ascii_hexdigit()), "invalid UUID {s:?}");
    let mut out = [0u8; 16];
    for i in 0..16 {
        out[i] = u8::from_str_radix(&hex[i * 2..i * 2 + 2], 16)?;
    }
    Ok(out)
}

fn random_uuid() -> Result<[u8; 16]> {
    let mut b = [0u8; 16];
    File::open("/dev/urandom")?.read_exact(&mut b)?;
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    Ok(b)
}

fn main() -> Result<()> {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 5 {
        bail!("usage: {} OS_RAW_IMAGE OUTPUT_RAW --gib N --volume-uuid UUID [--container-uuid UUID]", args[0]);
    }
    let os_path = PathBuf::from(&args[1]);
    let out_path = PathBuf::from(&args[2]);
    let mut gib: Option<u32> = None;
    let mut volume_uuid: Option<String> = None;
    let mut container_uuid: Option<String> = None;
    let mut i = 3;
    while i < args.len() {
        match args[i].as_str() {
            "--gib" => { i += 1; gib = Some(args.get(i).context("--gib needs a value")?.parse()?); }
            "--volume-uuid" => { i += 1; volume_uuid = Some(args.get(i).context("--volume-uuid needs a value")?.clone()); }
            "--container-uuid" => { i += 1; container_uuid = Some(args.get(i).context("--container-uuid needs a value")?.clone()); }
            other => bail!("unknown argument {other}"),
        }
        i += 1;
    }
    let gib = gib.context("--gib is required")?;
    ensure!((3..=1024).contains(&gib), "--gib must be in 3..1024");
    let volume_uuid = volume_uuid.context("--volume-uuid is required")?;
    let vol_uuid = parse_uuid(&volume_uuid)?;
    let nx_uuid = match container_uuid {
        Some(s) => parse_uuid(&s)?,
        None => random_uuid()?,
    };
    ensure!(!out_path.exists(), "refusing to overwrite {}", out_path.display());

    let img = OsImage::open(&os_path)?;
    let mut cur = 2u64;
    for part in TEMPLATE_PATH.split('/') {
        cur = img.catalog.child(cur, part).with_context(|| format!("resolving /{TEMPLATE_PATH} at {part}"))?;
    }
    let template_inode = img.catalog.inodes.get(&cur).with_context(|| format!("template inode {cur} missing"))?;
    ensure!(template_inode.mode & 0o170000 == 0o040000, "template path is not a directory");
    let (entries, sum) = template_entries(&img, cur)?;
    eprintln!(
        "template entries: {} (dirs={} files={} compressed={} symlinks={} regular_bytes={} compressed_rsrc_bytes={})",
        sum.total, sum.dirs, sum.files, sum.compressed, sum.symlinks, sum.regular_bytes, sum.compressed_rsrc_bytes
    );
    let mut seen = std::collections::HashSet::new();
    for e in &entries {
        ensure!(seen.insert(e.path.clone()), "duplicate path {}", e.path);
    }

    let block_count = gib as u64 * 1024 * 1024 * 1024 / BLOCK_SIZE as u64;
    let mut image = Image::new(block_count * BLOCK_SIZE as u64);
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .context("clock before Unix epoch")?
        .as_nanos() as u64;
    let sealed = {
        let mut cb = ContainerBuilder::new(&mut image, block_count, "Data", nx_uuid, vol_uuid, now, entries, true)?;
        cb.build()?;
        cb.sealed.clone()
    };
    let file = OpenOptions::new().read(true).write(true).create_new(true).open(&out_path)
        .with_context(|| format!("creating {}", out_path.display()))?;
    image.write_to(&file).with_context(|| format!("writing {}", out_path.display()))?;
    let mut bad = 0usize;
    for &(b, n) in &sealed {
        let mut obj = vec![0u8; n as usize * BLOCK_SIZE];
        file.read_exact_at(&mut obj, b * BLOCK_SIZE as u64)?;
        if !verify(&obj) {
            bad += 1;
        }
    }
    ensure!(bad == 0, "{bad} of {} sealed objects fail their checksum", sealed.len());
    println!(
        "{{\"entries\":{},\"dirs\":{},\"files\":{},\"compressed\":{},\"symlinks\":{},\"gib\":{},\"blocks\":{},\"volume_uuid\":\"{}\",\"container_uuid\":\"{}\",\"sealed_objects\":{}}}",
        sum.total, sum.dirs, sum.files, sum.compressed, sum.symlinks, gib, block_count,
        volume_uuid, hex_encode(&nx_uuid), sealed.len()
    );
    Ok(())
}
