"""Finite cell analysis of CAD solids without a body-fitted mesh.

The part sits in a regular grid of quadratic (27-node) cells. Cells crossed by
the surface are integrated over the real solid only: the triangles of the
surface are clipped to the grid and volume moments follow from them exactly.
Thin slivers of material are stabilised with a ghost penalty, supports are
imposed weakly (Nitsche), and systems are solved with multigrid-preconditioned
conjugate gradients.

Units: mm, N, MPa, tonne, second, kelvin, mW.
"""

from __future__ import annotations

import copy
import itertools

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import LinearOperator, cg, splu

SHAPE = np.array([[1, -3, 2], [0, 4, -4], [0, -1, 2]], float)  # 1D quadratic basis on 0..1
SLOPE = np.array([[-3, 4, 0], [4, -8, 0], [-1, 4, 0]], float)
NODES = np.array(list(itertools.product(range(3), repeat=3)))  # local node -> (ix, iy, iz)
CORNERS = np.array(list(itertools.product(range(2), repeat=3)))


class SolveError(ValueError):
    pass


def _pairs(a, b):
    """Coefficients of products a_i(x) * b_j(x): array [power, i, j]."""
    out = np.zeros((5, 3, 3))
    for i in range(3):
        for j in range(3):
            out[:, i, j] = np.convolve(a[i], b[j])
    return out


_TABLE = {(da, db): _pairs(SLOPE if da else SHAPE, SLOPE if db else SHAPE) for da in (0, 1) for db in (0, 1)}


def _tensor(da, db):
    """Moment coefficients of dN_a/dx_da * dN_b/dx_db (None = no derivative)."""
    axes = [_TABLE[(int(da == k), int(db == k))] for k in range(3)]
    ix, iy, iz = NODES.T
    x, y, z = axes[0][:, ix][:, :, ix], axes[1][:, iy][:, :, iy], axes[2][:, iz][:, :, iz]
    return np.einsum("pab,qab,rab->pqrab", x, y, z).reshape(125, 729)


C_GRAD = {(i, j): _tensor(i, j) for i in range(3) for j in range(3)}
C_MIXED = {i: _tensor(i, None) for i in range(3)}
C_MASS = _tensor(None, None)


def _contract(moments, table):
    return (moments.reshape(len(moments), 125) @ table).reshape(-1, 27, 27)


def basis(local):
    """Shape values [n,27] and local gradients [n,27,3] at local points."""
    powers = np.stack([np.ones_like(local), local, local**2], -1)  # n,3,3
    v, d = powers @ SHAPE.T, powers @ SLOPE.T
    ix, iy, iz = NODES.T
    vx, vy, vz = v[:, 0][:, ix], v[:, 1][:, iy], v[:, 2][:, iz]
    grads = np.stack([d[:, 0][:, ix] * vy * vz, vx * d[:, 1][:, iy] * vz, vx * vy * d[:, 2][:, iz]], -1)
    return vx * vy * vz, grads


def _gauss_triangle(n=4):
    x, w = np.polynomial.legendre.leggauss(n)
    x, w = (x + 1) / 2, w / 2
    a, b = np.meshgrid(x, x, indexing="ij")
    weight = np.outer(w * (1 - x), w)
    s, t = a.ravel(), ((1 - a) * b).ravel()
    return np.stack([1 - s - t, s, t], 1), weight.ravel() * 2  # weights sum to one


def clip(triangles, tags):
    """Cut triangles (grid units) along every grid plane, fully vectorised."""
    for axis in range(3):
        done_t, done_g, todo_t, todo_g = [], [], triangles, tags
        while len(todo_t):
            c = todo_t[:, :, axis]
            near = np.round(c)
            todo_t[:, :, axis] = c = np.where(np.abs(c - near) < 1e-9, near, c)
            low, high = c.min(1), c.max(1)
            first, last = np.floor(low) + 1, np.ceil(high) - 1
            split = first <= last
            done_t.append(todo_t[~split])
            done_g.append(todo_g[~split])
            t, g = todo_t[split], todo_g[split]
            if not len(t):
                break
            plane = np.round((first[split] + last[split]) / 2)
            d = t[:, :, axis] - plane[:, None]
            pos = (d > 0).sum(1)
            # put the vertex that is alone on its side first
            alone = np.where((pos == 1)[:, None], d > 0, d < 0)
            lead = alone.argmax(1)
            order = (lead[:, None] + np.arange(3)) % 3
            rows = np.arange(len(t))[:, None]
            t, d = t[rows, order], d[rows, order]
            a, b, e = t[:, 0], t[:, 1], t[:, 2]
            ab = a + (b - a) * (d[:, 0] / (d[:, 0] - d[:, 1]))[:, None]
            ae = a + (e - a) * (d[:, 0] / (d[:, 0] - d[:, 2]))[:, None]
            ab[:, axis] = ae[:, axis] = plane
            pieces = np.concatenate([np.stack([a, ab, ae], 1), np.stack([ab, b, e], 1), np.stack([ab, e, ae], 1)])
            labels = np.concatenate([g, g, g])
            size = np.linalg.norm(np.cross(pieces[:, 1] - pieces[:, 0], pieces[:, 2] - pieces[:, 0]), axis=1)
            keep = size > 1e-14
            todo_t, todo_g = pieces[keep], labels[keep]
        triangles, tags = np.concatenate(done_t), np.concatenate(done_g)
        if len(triangles) > 1_500_000:
            raise SolveError("This shape is too detailed for the chosen quality. Choose a faster quality.")
    return triangles, tags


class Surface:
    """Clipped surface of one part, with each piece assigned to its cell."""

    def __init__(self, vertices, triangles, face_of, origin, size, counts):
        cloud = (vertices[triangles] - origin) / size
        self.tri, self.face = clip(cloud, np.asarray(face_of))
        edges = np.cross(self.tri[:, 1] - self.tri[:, 0], self.tri[:, 2] - self.tri[:, 0]) / 2
        real = edges * np.array([size[1] * size[2], size[0] * size[2], size[0] * size[1]])
        self.area = np.linalg.norm(real, axis=1)
        self.normal = real / np.maximum(self.area, 1e-300)[:, None]
        self.projected = edges[:, 2]
        inward = self.tri.mean(1) - 1e-6 * self.normal
        self.cell = np.clip(np.floor(inward).astype(int), 0, np.array(counts) - 1)
        self.origin, self.size = origin, size

    def points(self, faces=None):
        """Quadrature on chosen faces: xyz, weights, normals, cells, local coordinates."""
        keep = np.ones(len(self.tri), bool) if faces is None else np.isin(self.face, faces)
        bary, w = _gauss_triangle(3)
        p = np.einsum("qv,nvk->nqk", bary, self.tri[keep]).reshape(-1, 3)
        cell = np.repeat(self.cell[keep], len(w), 0)
        return (p * self.size + self.origin, (self.area[keep][:, None] * w).ravel(),
                np.repeat(self.normal[keep], len(w), 0), cell, np.clip(p - cell, 0, 1))


def moments(surface, counts, degree=4):
    """Exact volume moments of the solid in every cell of the grid."""
    n = degree + 1
    total = int(np.prod(counts))
    inside, below = np.zeros((total, n * n * n)), np.zeros((total, n * n))
    bary, w = _gauss_triangle(5)
    useful = np.abs(surface.projected) > 1e-15
    tri, cells, area = surface.tri[useful], surface.cell[useful], surface.projected[useful]
    ids = np.ravel_multi_index(cells.T, counts)
    for at in range(0, len(tri), 20000):
        part = slice(at, at + 20000)
        local = np.einsum("qv,nvk->nqk", bary, tri[part]) - cells[part][:, None]
        weight = area[part][:, None] * w
        px = local[..., 0, None] ** np.arange(n)
        py = local[..., 1, None] ** np.arange(n)
        pz = local[..., 2, None] ** np.arange(1, n + 1) / np.arange(1, n + 1)
        flat = (weight[..., None, None] * px[..., :, None] * py[..., None, :]).reshape(*weight.shape, -1)
        chunk = (flat.transpose(0, 2, 1) @ pz).reshape(len(local), -1)
        gather = sparse.csr_matrix((np.ones(len(local)), (ids[part], np.arange(len(local)))), (total, len(local)))
        inside += gather @ chunk
        below += gather @ flat.sum(1)
    below = below.reshape(*counts, n * n)
    above = np.flip(np.cumsum(np.flip(below, 2), 2), 2) - below  # surfaces strictly above this cell
    full = above.reshape(total, n, n)[..., None] / np.arange(1, n + 1)
    return inside.reshape(total, n, n, n) + full


def full_moments(degree):
    return 1 / np.einsum("i,j,k->ijk", *([np.arange(1.0, degree + 2)] * 3))


FULL = full_moments(4)


class Grid:
    """Active cells and node numbering shared by every operator."""

    def __init__(self, surfaces, origin, size, counts, degree=4):
        self.surfaces, self.origin, self.size, self.counts = surfaces, origin, np.asarray(size), tuple(counts)
        per_part = [moments(s, self.counts, degree) for s in surfaces]
        fraction = np.stack([m[:, 0, 0, 0] for m in per_part])
        filled = fraction.sum(0)
        self.active = np.flatnonzero(filled > 1e-7)
        if not len(self.active):
            raise SolveError("The solid has no volume in the grid.")
        self.lookup = np.full(len(filled), -1)
        self.lookup[self.active] = np.arange(len(self.active))
        self.fraction = np.clip(fraction[:, self.active], 0, None)
        self.moments = [m[self.active] for m in per_part]
        for m, f in zip(self.moments, self.fraction):
            m[np.abs(f - 1) < 1e-9] = full_moments(degree)
            m[f < 1e-10] = 0
        self.volume = float(self.fraction.sum() * np.prod(size))
        self.ijk = np.stack(np.unravel_index(self.active, self.counts), 1)
        self.conn, self.nodes = self._number(self.ijk[:, None] * 2 + NODES, 2 * np.array(self.counts) + 1)
        self.xyz = self.nodes / 2 * self.size + origin
        self.cut = np.any(np.abs(self.fraction - 1) > 1e-9, 0) if len(surfaces) == 1 else \
            ~np.any(np.abs(self.fraction - 1) < 1e-9, 0)
        self.ghosts = [self._ghost(axis) for axis in range(3)]
        self._levels()

    @staticmethod
    def _number(lattice, shape):
        flat = np.ravel_multi_index(lattice.reshape(-1, 3).T, shape)
        used, inverse = np.unique(flat, return_inverse=True)
        return inverse.reshape(lattice.shape[:2]), np.stack(np.unravel_index(used, shape), 1)

    def _ghost(self, axis):
        """Pairs of neighbouring active cells of which at least one is cut."""
        step = np.zeros(3, int)
        step[axis] = 1
        other = self.ijk + step
        ok = other[:, axis] < self.counts[axis]
        left = np.flatnonzero(ok)
        right = self.lookup[np.ravel_multi_index(other[ok].T, self.counts)]
        keep = right >= 0
        left, right = left[keep], right[keep]
        keep = self.cut[left] | self.cut[right]
        left, right = left[keep], right[keep]
        # 45 nodes: 5 along the axis, 3 x 3 across
        order = [np.flatnonzero(NODES[:, axis] == k) for k in range(3)]
        return np.concatenate([self.conn[left][:, order[0]], self.conn[left][:, order[1]], self.conn[left][:, order[2]],
                               self.conn[right][:, order[1]], self.conn[right][:, order[2]]], 1), left, right

    def _levels(self):
        """Interpolation: quadratic nodes <- corner nodes <- coarser grids."""
        self.corner_conn, corners = self._number(self.ijk[:, None] + CORNERS, np.array(self.counts) + 1)
        line = np.array([[1, 0], [0.5, 0.5], [0, 1]])
        ix, iy, iz = NODES.T
        cx, cy, cz = CORNERS.T
        self.embed = line[ix][:, cx] * line[iy][:, cy] * line[iz][:, cz]
        self.prolong, lattice = [], corners
        rows, first = np.unique(self.conn, return_index=True)
        cell, local = np.unravel_index(first, self.conn.shape)
        self.prolong.append(sparse.csr_matrix((self.embed[local].ravel(), (np.repeat(rows, 8), self.corner_conn[cell].ravel())),
                                              (len(self.nodes), len(corners))))
        self.prolong[0].eliminate_zeros()
        while len(lattice) > 1500:
            base = lattice // 2
            odd = lattice % 2
            columns, values, row = [], [], []
            for corner in CORNERS:
                weight = np.prod(np.where(odd == 1, 0.5, 1 - corner), 1)
                keep = weight > 0
                columns.append((base + corner)[keep])
                values.append(weight[keep])
                row.append(np.flatnonzero(keep))
            columns = np.concatenate(columns)
            shape = columns.max(0) + 1
            used, inverse = np.unique(np.ravel_multi_index(columns.T, shape), return_inverse=True)
            if len(used) > 0.7 * len(lattice):
                break
            self.prolong.append(sparse.csr_matrix((np.concatenate(values), (np.concatenate(row), inverse)),
                                                  (len(lattice), len(used))))
            lattice = np.stack(np.unravel_index(used, shape), 1)


_JUMP = np.zeros((2, 5))
_JUMP[0, 2:] += SLOPE[:, 0]
_JUMP[0, :3] -= SLOPE[:, 0] + SLOPE[:, 1]
_JUMP[1, 2:] += SLOPE[:, 1]
_JUMP[1, :3] -= SLOPE[:, 1]
_LINE_MASS = np.array([[4, 2, -1], [2, 16, 2], [-1, 2, 4]]) / 30
_FACE = np.kron(_LINE_MASS, _LINE_MASS)
GHOST = np.kron(_JUMP[0:1].T @ _JUMP[0:1] + 0.25 * _JUMP[1:2].T @ _JUMP[1:2], _FACE)


class Operator:
    """Symmetric matrix stored cell by cell: shared matrix for full cells."""

    def __init__(self, grid, parts, components, shared, special_cells, special, ghost_scale):
        self.grid, self.c = grid, components
        n = len(grid.nodes)
        self.n = n * components
        self.shared = [(cells, matrix) for cells, matrix in shared if len(cells)]
        self.special_cells, self.special = special_cells, special
        self.ghost_scale = ghost_scale
        groups = [grid.conn[cells] for cells, _ in self.shared] + [grid.conn[special_cells]]
        flat = np.concatenate([g.ravel() for g in groups])
        self.scatter = sparse.csr_matrix((np.ones(len(flat)), (flat, np.arange(len(flat)))), (n, len(flat)))
        self.ghost_scatter = [sparse.csr_matrix((np.ones(g[0].size), (g[0].ravel(), np.arange(g[0].size))), (n, g[0].size))
                              for g in grid.ghosts]
        self.ghost = GHOST
        del parts

    def single(self):
        """The same matrix in single precision: half the work, for steps that only guide the solver."""
        other = copy.copy(self)
        other.shared = [(cells, matrix.astype("f4")) for cells, matrix in self.shared]
        other.special, other.ghost = self.special.astype("f4"), GHOST.astype("f4")
        other.scatter = self.scatter.astype("f4")
        other.ghost_scatter = [m.astype("f4") for m in self.ghost_scatter]
        other.ghost_scale = None if self.ghost_scale is None else [np.asarray(x, "f4") for x in self.ghost_scale]
        return other

    def __matmul__(self, x):
        # Works for one vector or a block of vectors; each node carries c * k numbers.
        grid, k = self.grid, 1 if x.ndim == 1 else x.shape[1]
        wide, dofs = self.c * k, 27 * self.c
        u, pieces = x.reshape(-1, wide), []
        for cells, matrix in self.shared:
            local = u[grid.conn[cells]].reshape(len(cells), dofs, k)
            if k == 1:
                pieces.append((local[..., 0] @ matrix).reshape(-1, wide))
            else:
                flat = local.transpose(0, 2, 1).reshape(-1, dofs) @ matrix
                pieces.append(flat.reshape(len(cells), k, dofs).transpose(0, 2, 1).reshape(-1, wide))
        if len(self.special_cells):
            local = u[grid.conn[self.special_cells]].reshape(len(self.special_cells), dofs, k)
            pieces.append((self.special @ local).reshape(-1, wide))
        out = self.scatter @ np.concatenate(pieces)
        for axis, (conn, _, _) in enumerate(grid.ghosts):
            if len(conn) and self.ghost_scale is not None:
                local = (self.ghost @ u[conn].transpose(1, 0, 2).reshape(conn.shape[1], -1)).reshape(conn.shape[1], len(conn), wide)
                local = local.transpose(1, 0, 2) * self.ghost_scale[axis][:, None, None]
                out += self.ghost_scatter[axis] @ local.reshape(-1, wide)
        return out.reshape(x.shape)

    def diagonal(self):
        parts = [np.broadcast_to(np.diag(m), (len(cells), len(m))).reshape(-1, self.c) for cells, m in self.shared]
        if len(self.special_cells):
            parts.append(np.einsum("nii->ni", self.special).reshape(-1, self.c))
        out = self.scatter @ np.concatenate(parts)
        for axis, (conn, _, _) in enumerate(self.grid.ghosts):
            if len(conn) and self.ghost_scale is not None:
                d = np.outer(self.ghost_scale[axis], np.diag(GHOST)).ravel()
                out += (self.ghost_scatter[axis] @ d)[:, None]
        return out.ravel()

    def corner_matrix(self):
        """Galerkin matrix on the linear corner nodes, assembled as sparse."""
        grid, c = self.grid, self.c
        embed = np.kron(grid.embed, np.eye(c))
        size = int(grid.corner_conn.max()) + 1
        total = sparse.csr_matrix((size * c, size * c))

        def add(conn, matrices):
            dofs = (conn[:, :, None] * c + np.arange(c)).reshape(len(conn), -1)
            k = dofs.shape[1]
            return sparse.csr_matrix((np.asarray(matrices).ravel(), (np.repeat(dofs, k, 1).ravel(), np.tile(dofs, (1, k)).ravel())),
                                     (size * c, size * c))

        for cells, matrix in self.shared:
            small = embed.T @ matrix @ embed
            total = total + add(grid.corner_conn[cells], np.broadcast_to(small, (len(cells), *small.shape)))
        for at in range(0, len(self.special_cells), 4000):
            cells = self.special_cells[at:at + 4000]
            total = total + add(grid.corner_conn[cells], embed.T @ (self.special[at:at + 4000] @ embed))
        if self.ghost_scale is not None:
            line = np.array([[1, 0, 0], [0.5, 0.5, 0], [0, 1, 0], [0, 0.5, 0.5], [0, 0, 1]])
            across = np.array([[1, 0], [0.5, 0.5], [0, 1]])
            for axis, (conn, left, right) in enumerate(grid.ghosts):
                if not len(conn):
                    continue
                small = np.kron(line, np.kron(across, across))
                small = np.kron(small.T @ GHOST @ small, np.eye(c))
                low, high = (np.flatnonzero(CORNERS[:, axis] == k) for k in (0, 1))
                near = np.concatenate([grid.corner_conn[left][:, low], grid.corner_conn[left][:, high],
                                       grid.corner_conn[right][:, high]], 1)
                total = total + add(near, small[None] * self.ghost_scale[axis][:, None, None])
        return total.tocsr()


class Multigrid:
    def __init__(self, operator, smoothing=3):
        self.steps, c = smoothing, operator.c
        self.a, self.p = [operator], []
        matrix = operator.corner_matrix()
        for level, prolong in enumerate(operator.grid.prolong):
            self.p.append(sparse.kron(prolong, sparse.identity(c), format="csr"))
            if level:
                matrix = (self.p[-1].T @ matrix @ self.p[-1]).tocsr()
            self.a.append(matrix)
        last = self.a[-1]
        shift = 1e-10 * np.abs(last.diagonal()).max()
        self.solve = splu((last + shift * sparse.identity(last.shape[0])).tocsc()).solve
        self.d, self.top = [], []
        rng = np.random.default_rng(7)
        for a in self.a[:-1]:
            d = a.diagonal()
            d = np.where(d > 0, d, 1.0)
            x = rng.standard_normal(len(d))
            for _ in range(12):
                x = (a @ x) / d
                x /= np.linalg.norm(x)
            self.d.append(d)
            self.top.append(1.15 * float(x @ ((a @ x) / d)))
        # The outer solver works in full precision and checks the result, so its guide can be single.
        self.a = [operator.single(), *(m.astype("f4") for m in self.a[1:])]
        self.p, self.d = [m.astype("f4") for m in self.p], [d.astype("f4") for d in self.d]

    def smooth(self, level, b, x):
        """Chebyshev polynomial smoother; symmetric, so CG stays valid."""
        a, d, high = self.a[level], self.d[level], self.top[level]
        d = d if b.ndim == 1 else d[:, None]
        low = high / 8
        centre, half = (high + low) / 2, (high - low) / 2
        r = b - a @ x if x is not None else b
        x = np.zeros_like(b) if x is None else x
        rho = half / centre
        step = (r / d) / centre
        for _ in range(self.steps - 1):
            x = x + step
            r = r - a @ step
            new = 1 / (2 * centre / half - rho)
            step = new * rho * step + 2 * new / half * (r / d)
            rho = new
        return x + step

    def cycle(self, b):
        scale = np.maximum(np.abs(b).max(0), 1e-300)  # keeps very small numbers inside single precision
        return self._cycle((b / scale).astype("f4"), 0).astype(float) * scale

    def _cycle(self, b, level):
        if level == len(self.p):
            return self.solve(b.astype(float)).astype("f4")
        x = self.smooth(level, b, None)
        coarse = self._cycle(self.p[level].T @ (b - self.a[level] @ x), level + 1)
        return self.smooth(level, b, x + self.p[level] @ coarse)


def solve(operator, rhs, multigrid=None, tolerance=1e-8, limit=400):
    multigrid = multigrid or Multigrid(operator)
    if not np.any(rhs):
        return np.zeros_like(rhs), {"iterations": 0, "residual": 0.0}
    count = [0]
    a = LinearOperator((operator.n, operator.n), matvec=lambda v: operator @ v)
    m = LinearOperator((operator.n, operator.n), matvec=multigrid.cycle)
    x, code = cg(a, rhs, rtol=tolerance, maxiter=limit, M=m, callback=lambda _: count.__setitem__(0, count[0] + 1))
    residual = float(np.linalg.norm(rhs - operator @ x) / np.linalg.norm(rhs))
    if code or residual > 100 * tolerance:
        raise SolveError("The solver did not converge. Check that the part is held firmly, or choose another quality.")
    return x, {"iterations": count[0], "residual": residual}


# ---- physics ---------------------------------------------------------------
def elastic(grid, materials):
    """materials: [(E, nu)] per part. Returns (operator pieces) for a bonded assembly."""
    return _assemble(grid, 3, lambda part, m: _elastic_cells(m, grid.size, *materials[part]),
                     [e for e, _ in materials], 0.005, stiffness=True)


def _elastic_cells(m, size, young, poisson):
    lam, mu = young * poisson / (1 + poisson) / (1 - 2 * poisson), young / 2 / (1 + poisson)
    m, volume = m[:, :5, :5, :5], np.prod(size)
    out = np.zeros((len(m), 27, 3, 27, 3))
    trace = 0
    for i in range(3):
        for j in range(3):
            g = _contract(m, C_GRAD[(i, j)]) * volume / size[i] / size[j]
            out[:, :, i, :, j] += lam * g
            out[:, :, j, :, i] += mu * g
            if i == j:
                trace = trace + g
    for i in range(3):
        out[:, :, i, :, i] += mu * trace
    return out.reshape(len(m), 81, 81)


def mass(grid, densities, components=3):
    def cells(part, m):
        g = _contract(m[:, :5, :5, :5], C_MASS) * np.prod(grid.size) * densities[part]
        return np.einsum("nab,ij->naibj", g, np.eye(components)).reshape(len(m), 27 * components, 27 * components)
    return _assemble(grid, components, cells, densities, 0.005, stiffness=False)


def conduction(grid, conductivities):
    def cells(part, m):
        return sum(_contract(m[:, :5, :5, :5], C_GRAD[(i, i)]) / grid.size[i] ** 2 for i in range(3)) \
            * np.prod(grid.size) * conductivities[part]
    return _assemble(grid, 1, cells, conductivities, 0.005, stiffness=True)


def geometric(grid, stress):
    """Stress stiffness for buckling. stress: [cells, 4, 3, 3] as s0 + s1 xi + s2 eta + s3 zeta."""
    total = np.zeros((len(grid.active), 27, 27))
    for part, m in enumerate(grid.moments):
        shifted = [m[:, :5, :5, :5], m[:, 1:, :5, :5], m[:, :5, 1:, :5], m[:, :5, :5, 1:]]
        for i in range(3):
            for j in range(3):
                for k in range(4):
                    weight = stress[part][:, k, i, j] * np.prod(grid.size) / grid.size[i] / grid.size[j]
                    total += _contract(shifted[k] * weight[:, None, None, None], C_GRAD[(i, j)])
    special = np.einsum("nab,ij->naibj", total, np.eye(3)).reshape(-1, 81, 81)
    return Operator(grid, None, 3, [], np.arange(len(grid.active)), special, None)


def _assemble(grid, c, cells, strengths, gamma, stiffness):
    shared, taken = [], np.zeros(len(grid.active), bool)
    for part in range(len(grid.moments)):
        only = np.abs(grid.fraction[part] - 1) < 1e-9
        only &= np.abs(grid.fraction.sum(0) - 1) < 1e-9
        shared.append((np.flatnonzero(only), cells(part, FULL[None])[0]))
        taken |= only
    rest = np.flatnonzero(~taken)
    special = np.zeros((len(rest), 27 * c, 27 * c))
    for part, m in enumerate(grid.moments):
        for at in range(0, len(rest), 2000):
            chosen = rest[at:at + 2000]
            has = grid.fraction[part][chosen] > 1e-10
            if has.any():
                special[at:at + 2000][has] += cells(part, m[chosen[has]])
    strength = np.max(np.where(grid.fraction > 1e-10, np.asarray(strengths, float)[:, None], 0), 0)
    volume = np.prod(grid.size)
    scale = [gamma * np.maximum(strength[left], strength[right]) * volume / (grid.size[axis] ** 2 if stiffness else 1)
             for axis, (_, left, right) in enumerate(grid.ghosts)]
    return Operator(grid, None, c, shared, rest, special, scale)


def with_cells(operator, additions):
    """Add support matrices to chosen cells. additions: {cell: matrix}."""
    if not additions:
        return operator
    grid, extra = operator.grid, np.array(sorted(additions))
    where = {cell: i for i, cell in enumerate(operator.special_cells)}
    shared, moved = [], {}
    for cells, matrix in operator.shared:
        out = np.isin(cells, extra)
        moved.update({cell: matrix for cell in cells[out]})
        shared.append((cells[~out], matrix))
    special = list(operator.special_cells) + sorted(moved)
    stack = np.concatenate([operator.special, np.array([moved[c] for c in sorted(moved)]).reshape(-1, *additions[extra[0]].shape)])
    where = {cell: i for i, cell in enumerate(special)}
    for cell, matrix in additions.items():
        stack[where[cell]] += matrix
    return Operator(grid, None, operator.c, shared, np.array(special, int), stack, operator.ghost_scale)


def strain_rows(grads, size):
    """Engineering strain rows [n, 6, 81]: xx yy zz xy yz zx."""
    g = grads / size
    out = np.zeros((len(g), 6, 27, 3))
    out[:, 0, :, 0], out[:, 1, :, 1], out[:, 2, :, 2] = g[..., 0], g[..., 1], g[..., 2]
    out[:, 3, :, 0], out[:, 3, :, 1] = g[..., 1], g[..., 0]
    out[:, 4, :, 1], out[:, 4, :, 2] = g[..., 2], g[..., 1]
    out[:, 5, :, 2], out[:, 5, :, 0] = g[..., 0], g[..., 2]
    return out.reshape(len(g), 6, 81)


def hooke(young, poisson):
    lam, mu = young * poisson / (1 + poisson) / (1 - 2 * poisson), young / 2 / (1 + poisson)
    d = np.zeros((6, 6))
    d[:3, :3] = lam
    d[range(3), range(3)] += 2 * mu
    d[range(3, 6), range(3, 6)] = mu
    return d


VOIGT = ((0, 0), (1, 1), (2, 2), (0, 1), (1, 2), (2, 0))


def traction_rows(rows, material, normals):
    """Traction sigma.n as rows [n, 3, 81]."""
    s = np.einsum("ij,njk->nik", hooke(*material), rows)
    n = normals
    return np.stack([s[:, 0] * n[:, :1] + s[:, 3] * n[:, 1:2] + s[:, 5] * n[:, 2:],
                     s[:, 3] * n[:, :1] + s[:, 1] * n[:, 1:2] + s[:, 4] * n[:, 2:],
                     s[:, 5] * n[:, :1] + s[:, 4] * n[:, 1:2] + s[:, 2] * n[:, 2:]], 1)


def point_cells(grid, cell):
    index = grid.lookup[np.ravel_multi_index(cell.T, grid.counts)]
    return index, index >= 0


def support(grid, part, material, faces, projector, target=None, thermal=0.0, strength=40.0):
    """Nitsche support. projector(normals) -> [n,3,3] of the directions held."""
    xyz, w, normals, cell, local = grid.surfaces[part].points(faces)
    index, ok = point_cells(grid, cell)
    xyz, w, normals, index, local = xyz[ok], w[ok], normals[ok], index[ok], local[ok]
    values, grads = basis(local)
    held = projector(normals)
    move = np.zeros((len(w), 3)) if target is None else np.broadcast_to(target, (len(w), 3))
    beta = strength * material[0] / float(np.min(grid.size))
    additions, load = {}, np.zeros((len(grid.nodes), 3))
    records = []
    order = np.argsort(index, kind="stable")
    for group in np.split(order, np.flatnonzero(np.diff(index[order])) + 1) if len(order) else []:
        cell_id, weight, p = int(index[group[0]]), w[group], held[group]
        shape = (values[group][:, None, :, None] * np.eye(3)[:, None, :]).reshape(len(group), 3, 81)
        pull = traction_rows(strain_rows(grads[group], grid.size), material, normals[group])
        ps, pp = p @ shape, p @ pull
        right = (shape * weight[:, None, None]).reshape(-1, 81)
        mixed = pp.reshape(-1, 81).T @ right
        additions[cell_id] = -mixed - mixed.T + beta * (ps.reshape(-1, 81).T @ right)
        g = (p @ move[group][:, :, None])[..., 0]
        heat = thermal * (p @ normals[group][:, :, None])[..., 0]
        f = (beta * ps - pp).reshape(-1, 81).T @ (g * weight[:, None]).ravel() - right.T @ heat.ravel()
        np.add.at(load, grid.conn[cell_id], f.reshape(27, 3))
        records.append((cell_id, weight, ps, pp, g, heat, xyz[group]))

    def reaction(u):
        """Force and moment (about the origin) that the support puts on the part."""
        force, moment = np.zeros(3), np.zeros(3)
        for cell_id, weight, ps, pp, g, heat, at in records:
            x = u.reshape(-1, 3)[grid.conn[cell_id]].ravel()
            t = (pp @ x - heat - beta * (ps @ x - g)) * weight[:, None]
            force += t.sum(0)
            moment += np.cross(at, t).sum(0)
        return force, moment

    return additions, load.ravel(), reaction, float(w.sum())


def surface_load(grid, part, faces, traction):
    """traction(xyz, normals, weights) -> [n,3] or [n]. Returns nodal load and totals."""
    xyz, w, normals, cell, local = grid.surfaces[part].points(faces)
    index, ok = point_cells(grid, cell)
    xyz, w, normals, index, local = xyz[ok], w[ok], normals[ok], index[ok], local[ok]
    if not len(w):
        raise SolveError("A load is on a face that has no material behind it.")
    t = np.atleast_2d(np.asarray(traction(xyz, normals, w), float).T).T
    values, _ = basis(local)
    load = np.zeros((len(grid.nodes), t.shape[1]))
    np.add.at(load, grid.conn[index], values[:, :, None] * (t * w[:, None])[:, None, :])
    force = (t * w[:, None]).sum(0)
    moment = np.cross(xyz, t * w[:, None]).sum(0) if t.shape[1] == 3 else None
    return load.ravel(), force, moment


def thermal_load(grid, materials, expansions, change):
    """Load from free thermal strain; ``change`` is the temperature rise at every node."""
    load = np.zeros((len(grid.nodes), 3))
    for part, m in enumerate(grid.moments):
        young, poisson = materials[part]
        factor = young * expansions[part] / (1 - 2 * poisson)
        has = np.flatnonzero(grid.fraction[part] > 1e-10)
        for i in range(3):
            g = _contract(m[has][:, :5, :5, :5], C_MIXED[i]) * np.prod(grid.size) / grid.size[i]
            np.add.at(load[:, i], grid.conn[has], np.einsum("nab,nb->na", g, change[grid.conn[has]]) * factor)
    return load.ravel()


def stress_at(grid, part, material, u, cell_index, local, thermal=None):
    """Stress [n,6] (xx yy zz xy yz zx) and displacement [n,3] at points inside cells."""
    d, out, move = hooke(*material), [], []
    for at in range(0, len(cell_index), 20000):
        values, grads = basis(local[at:at + 20000])
        x = u.reshape(-1, 3)[grid.conn[cell_index[at:at + 20000]]]
        g = np.einsum("nai,naj->nij", grads / grid.size, x)
        strain = np.stack([g[:, 0, 0], g[:, 1, 1], g[:, 2, 2], g[:, 0, 1] + g[:, 1, 0],
                           g[:, 1, 2] + g[:, 2, 1], g[:, 2, 0] + g[:, 0, 2]], 1)
        if thermal is not None:
            alpha, change = thermal
            strain[:, :3] -= alpha * np.einsum("na,na->n", values, change[grid.conn[cell_index[at:at + 20000]]])[:, None]
        out.append(strain @ d)
        move.append(np.einsum("na,naj->nj", values, x))
    return np.concatenate(out), np.concatenate(move)


def von_mises(s):
    x, y, z, xy, yz, zx = s.T
    return np.sqrt(np.maximum(0, 0.5 * ((x - y) ** 2 + (y - z) ** 2 + (z - x) ** 2) + 3 * (xy**2 + yz**2 + zx**2)))


def tensors(s):
    out = np.zeros((len(s), 3, 3))
    for k, (i, j) in enumerate(VOIGT):
        out[:, i, j] = out[:, j, i] = s[:, k]
    return out


def eigen(a, b, count, preconditioner, largest, guess=None, limit=150):
    """The wanted a x = value b x, by block conjugate gradients (LOBPCG), with the relative error of each."""
    rng = np.random.default_rng(3)
    size = min(count + max(4, count // 2), a.n // 4)
    x = rng.standard_normal((a.n, size))
    if guess is not None:
        x[:, :min(size, guess.shape[1])] = guess[:, :size]
    x = preconditioner(b @ x)
    # Each block holds the vectors and their products with a and b, so no product is worked out twice.
    x, values = _ritz([x], [a @ x], [b @ x], size, largest)[:2]
    step, previous = None, None
    for turn in range(limit):
        rest = x[1] - x[2] * values
        error = np.linalg.norm(rest, axis=0) / np.maximum(np.linalg.norm(x[1], axis=0), 1e-300)
        # Both must hold: a value can stand still for a moment while its vector is still wrong.
        if previous is not None and np.all(error[:count] < 1e-3) \
                and np.all(np.abs(values - previous)[:count] <= 1e-6 * np.abs(values[:count]).max()):
            break
        # Nothing there to find, for example buckling of a part that is only pulled: still all error, still moving.
        if turn >= 40 and error[:count].min() > 0.5 and np.all(np.abs(values - previous)[:count] > 1e-3 * np.abs(values[:count])):
            break
        previous = values
        w = preconditioner(rest)
        w = w - x[0] @ (x[2].T @ w)
        groups = [x, (w, a @ w, b @ w), *([step] if step else [])]
        x, values, step = _ritz(*zip(*groups), size, largest)
    vectors, values = x[0][:, :count], values[:count]
    left, right = a @ vectors, b @ vectors
    error = np.linalg.norm(left - right * values, axis=0) / np.maximum(np.linalg.norm(left, axis=0), 1e-300)
    return values, vectors, error


def _ritz(s, a_s, b_s, size, largest):
    """Best vectors in the span of the blocks, their values, and the part that does not come from the first block."""
    s, a_s, b_s = (np.concatenate(p, 1) for p in (s, a_s, b_s))
    scale = 1 / np.sqrt(np.maximum(np.einsum("ij,ij->j", s, b_s), 1e-300))
    gram = scale[:, None] * (s.T @ b_s) * scale
    g, v = np.linalg.eigh((gram + gram.T) / 2)
    keep = g > 1e-12 * g[-1]  # directions that repeat each other are left out
    base = scale[:, None] * v[:, keep] / np.sqrt(g[keep])
    h = base.T @ (s.T @ a_s) @ base
    values, y = np.linalg.eigh((h + h.T) / 2)
    order = np.argsort(values)[::-1 if largest else 1][:size]
    c = base @ y[:, order]
    move = c[size:]
    step = tuple(m[:, size:] @ move for m in (s, a_s, b_s)) if len(move) else None
    return tuple(m @ c for m in (s, a_s, b_s)), values[order], step
