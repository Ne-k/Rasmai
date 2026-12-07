use std::io::{Read, Write};
use std::thread;

// the iteration limits and ridge of _fit_numpy
const BAND_STEPS: usize = 40;
const BAND_TOLERANCE: f64 = 1e-7;
const BAND_RIDGE: f64 = 1e-2;
const SLOPE_RIDGE: f64 = 1e-6;
const OFFSET_STEPS: usize = 40;
const OFFSET_TOLERANCE: f64 = 1e-6;
const CLIP: f64 = 30.0;

fn take<'a>(input: &mut &'a [u8], bytes: usize) -> &'a [u8] {
    if input.len() < bytes {
        fail("the input is shorter than its header says");
    }
    let (head, tail) = input.split_at(bytes);
    *input = tail;
    head
}

fn fail(reason: &str) -> ! {
    eprintln!("cohort-fit: {reason}");
    std::process::exit(2)
}

fn u64s(bytes: &[u8]) -> Vec<usize> {
    bytes.chunks_exact(8).map(|c| u64::from_le_bytes(c.try_into().unwrap()) as usize).collect()
}

fn u32s(bytes: &[u8]) -> Vec<u32> {
    bytes.chunks_exact(4).map(|c| u32::from_le_bytes(c.try_into().unwrap())).collect()
}

fn f64s(bytes: &[u8]) -> Vec<f64> {
    bytes.chunks_exact(8).map(|c| f64::from_le_bytes(c.try_into().unwrap())).collect()
}

fn sigmoid(z: f64) -> f64 {
    1.0 / (1.0 + (-z.clamp(-CLIP, CLIP)).exp())
}

/// Solve `a x = b` in place by Gaussian elimination with partial pivoting; `a` is `n` by `n`, row-major.
fn solve(a: &mut [f64], b: &mut [f64], n: usize) {
    for col in 0..n {
        let pivot = (col..n).max_by(|&i, &j| a[i * n + col].abs().total_cmp(&a[j * n + col].abs())).unwrap();
        if a[pivot * n + col] == 0.0 {
            fail("the band system is singular");
        }
        if pivot != col {
            for k in 0..n {
                a.swap(col * n + k, pivot * n + k);
            }
            b.swap(col, pivot);
        }
        for row in col + 1..n {
            let factor = a[row * n + col] / a[col * n + col];
            if factor != 0.0 {
                for k in col..n {
                    a[row * n + k] -= factor * a[col * n + k];
                }
                b[row] -= factor * b[col];
            }
        }
    }
    for row in (0..n).rev() {
        let tail: f64 = (row + 1..n).map(|k| a[row * n + k] * b[k]).sum();
        b[row] = (b[row] - tail) / a[row * n + row];
    }
}

const CHUNKS: usize = 8;

/// Every (player, chart, beat) pair, a player's pairs together.
struct Pairs<'a> {
    indptr: &'a [usize],
    cols: &'a [u8],        // u32 each, as they arrived
    beat: &'a [u8],
    charts: usize,
    cuts: Vec<usize>,      // the players between two neighbours are one chunk; each chunk has about as many pairs
}

impl Pairs<'_> {
    fn chart(&self, i: usize) -> usize {
        u32::from_le_bytes(self.cols[4 * i..4 * i + 4].try_into().unwrap()) as usize
    }

    /// For every chart, the sum over its pairs of the two numbers `f(player, chart, beat)` gives.
    fn sums<F: Fn(usize, usize, f64) -> [f64; 2] + Sync>(&self, f: F) -> Vec<[f64; 2]> {
        let parts: Vec<Vec<[f64; 2]>> = thread::scope(|scope| {
            let running: Vec<_> = self.cuts.windows(2).map(|cut| {
                let f = &f;
                scope.spawn(move || {
                    let mut sums = vec![[0.0; 2]; self.charts];
                    for u in cut[0]..cut[1] {
                        for i in self.indptr[u]..self.indptr[u + 1] {
                            let c = self.chart(i);
                            let [a, b] = f(u, c, self.beat[i] as f64);
                            sums[c][0] += a;
                            sums[c][1] += b;
                        }
                    }
                    sums
                })
            }).collect();
            running.into_iter().map(|thread| thread.join().unwrap()).collect()
        });
        let mut total = vec![[0.0; 2]; self.charts];
        for part in &parts {
            for (sum, add) in total.iter_mut().zip(part) {
                sum[0] += add[0];
                sum[1] += add[1];
            }
        }
        total
    }
}

fn main() {
    let mut raw = Vec::new();
    std::io::stdin().lock().read_to_end(&mut raw).unwrap_or_else(|_| fail("could not read the input"));
    let mut input = raw.as_slice();
    let header = u64s(take(&mut input, 32));
    let (pairs, players, charts, bands) = (header[0], header[1], header[2], header[3]);
    let prior = f64s(take(&mut input, 8))[0];
    if pairs == 0 || players == 0 || charts == 0 || bands == 0 || pairs > u32::MAX as usize || !(prior > 0.0) {
        fail("the header makes no cohort");
    }
    let indptr = u64s(take(&mut input, (players + 1) * 8));
    let cols = take(&mut input, pairs * 4);
    let beat = take(&mut input, pairs);
    let rating = f64s(take(&mut input, players * 8));
    let band = u32s(take(&mut input, charts * 4));
    if !input.is_empty() || indptr[0] != 0 || indptr[players] != pairs || indptr.windows(2).any(|w| w[0] > w[1])
        || band.iter().any(|&k| k as usize >= bands) || rating.iter().any(|r| !r.is_finite())
    {
        fail("the arrays do not fit the header");
    }
    let cuts = (0..=CHUNKS).map(|t| indptr.partition_point(|&s| s < pairs * t / CHUNKS).min(players)).collect();
    let all = Pairs { indptr: &indptr, cols, beat, charts, cuts };
    if (0..pairs).any(|i| all.chart(i) >= charts) {
        fail("a pair is on a chart that is not there");
    }

    // how many pairs each player has in each band, and how many of those reached the target
    let mut played = vec![0u32; players * bands];
    let mut reached = vec![0u32; players * bands];
    for u in 0..players {
        for i in indptr[u]..indptr[u + 1] {
            let cell = u * bands + band[all.chart(i)] as usize;
            played[cell] += 1;
            reached[cell] += beat[i] as u32;
        }
    }
    let count = all.sums(|_, _, beat| [1.0, beat]);    // per chart: its players, and those who reached the target

    // one base per band and a rating slope, by Newton steps on the ridge-penalised logistic likelihood
    let mean = count.iter().map(|c| c[1]).sum::<f64>() / pairs as f64;
    let size = bands + 1;
    let mut beta = vec![((mean + 1e-3) / (1.0 - mean + 1e-3)).ln(); size];
    beta[bands] = 0.0;
    let ridge = |k: usize| if k < bands { BAND_RIDGE } else { SLOPE_RIDGE };
    for _ in 0..BAND_STEPS {
        let mut hess = vec![0.0; size * size];
        let mut grad = vec![0.0; size];
        for u in 0..players {
            let r = rating[u];
            for k in 0..bands {
                let n = played[u * bands + k] as f64;
                if n == 0.0 {
                    continue;
                }
                let p = sigmoid(beta[k] + beta[bands] * r);
                let w = n * p * (1.0 - p);
                let miss = reached[u * bands + k] as f64 - n * p;
                hess[k * size + k] += w;
                hess[k * size + bands] += w * r;
                hess[bands * size + bands] += w * r * r;
                grad[k] += miss;
                grad[bands] += miss * r;
            }
        }
        for k in 0..size {
            hess[bands * size + k] = hess[k * size + bands];
            hess[k * size + k] += ridge(k);
            grad[k] -= ridge(k) * beta[k];
        }
        solve(&mut hess, &mut grad, size);
        let mut largest = 0.0f64;
        for k in 0..size {
            beta[k] += grad[k];
            largest = largest.max(grad[k].abs());
        }
        if !(largest >= BAND_TOLERANCE) {
            break;
        }
    }

    // exp(-(base + offset)) for a pair is `player[u] * factor[c]`; the exponents are bounded so no factor is 0 or infinite
    let (low, high) = ((-CLIP).exp(), CLIP.exp());
    let player: Vec<f64> = rating.iter().map(|r| (-(beta[bands] * r).clamp(-300.0, 300.0)).exp()).collect();
    let factors = |offset: &[f64]| -> Vec<f64> {
        (0..charts).map(|c| (-(beta[band[c] as usize] + offset[c]).clamp(-300.0, 300.0)).exp()).collect()
    };
    let chance = |factor: &[f64], u: usize, c: usize| 1.0 / (1.0 + (player[u] * factor[c]).clamp(low, high));
    // per chart: the sum of (beat - p) and of p (1 - p) over its players, p being the chance with these offsets
    let fit = |offset: &[f64]| {
        let factor = factors(offset);
        all.sums(|u, c, beat| {
            let p = chance(&factor, u, c);
            [beat - p, p * (1.0 - p)]
        })
    };

    let mut offset = vec![0.0; charts];
    for _ in 0..OFFSET_STEPS {
        let found = fit(&offset);
        let mut largest = 0.0f64;
        for c in 0..charts {
            let step = (found[c][0] - offset[c] / prior) / (found[c][1] + 1.0 / prior);
            offset[c] += step;
            largest = largest.max(step.abs());
        }
        if !(largest >= OFFSET_TOLERANCE) {
            break;
        }
    }
    let found = fit(&offset);
    let level = factors(&vec![0.0; charts]);
    let expected = all.sums(|u, c, _| [chance(&level, u, c), 0.0]);

    let mut out = Vec::with_capacity(charts * 40);
    let mut put = |value: &dyn Fn(usize) -> f64| (0..charts).for_each(|c| out.extend_from_slice(&value(c).to_le_bytes()));
    let seen = |c: usize| count[c][0].max(1.0);
    put(&|c| count[c][1] / seen(c));
    put(&|c| expected[c][0] / seen(c));
    put(&|c| count[c][0]);
    put(&|c| offset[c]);
    put(&|c| 1.0 / (found[c][1] + 1.0 / prior).sqrt());
    std::io::stdout().lock().write_all(&out).unwrap_or_else(|_| fail("could not write the answer"));
}
